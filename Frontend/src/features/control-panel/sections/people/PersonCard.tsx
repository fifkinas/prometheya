import { Archive, Save, ShieldOff } from 'lucide-react';

import type { StaffMember } from '@/api/admin.api';
import type { LiveAttendanceRow } from '@/api/director.api';
import {
    Badge,
    Button,
    Card,
    EmptyState,
    Input,
    Select,
    TabPanel,
    Tabs,
    type TabItem,
} from '@/components/ui';
import DossierAttendance from '@/features/control-panel/sections/dossier/DossierAttendance';
import DossierDoorLine from '@/features/control-panel/sections/dossier/DossierDoorLine';
import DossierContacts from '@/features/control-panel/sections/dossier/DossierContacts';
import DossierPhoto from '@/features/control-panel/sections/dossier/DossierPhoto';
import DossierPasswordForm from '@/features/control-panel/sections/dossier/DossierPasswordForm';
import DossierRights, {
    DossierFlagsBlock,
    RIGHTS_TAB_REFUSAL,
} from '@/features/control-panel/sections/dossier/DossierRights';
import DossierBadge from '@/features/control-panel/sections/dossier/DossierBadge';
import DossierStationPin from '@/features/control-panel/sections/dossier/DossierStationPin';
import DossierViewAs from '@/features/control-panel/sections/dossier/DossierViewAs';
import DossierVisibility from '@/features/control-panel/sections/dossier/DossierVisibility';
import { useWorkerDossier } from '@/features/control-panel/sections/dossier/useWorkerDossier';
import PersonJournal from '@/features/control-panel/sections/people/PersonJournal';
import PersonOutput from '@/features/control-panel/sections/people/PersonOutput';
import PersonDayTimeline from '@/features/control-panel/sections/people/PersonDayTimeline';
import WorkerPaymentsPanel from '@/features/control-panel/sections/payments/WorkerPaymentsPanel';
import { doorLine } from '@/features/staff/doorLine';
import { usePersistentState } from '@/hooks/usePersistentState';
import { formatFullDate, todayLocalISO } from '@/lib/date';
import { trialLine } from '@/lib/trialProgress';
import {
    EMPLOYMENT_LABELS,
    EMPLOYMENT_OPTIONS,
    EMPLOYMENT_TONE,
    type EmploymentKind,
} from '@/lib/employment';
import { useSpecLabels } from '@/features/staff/useSpecLabels';

interface PersonCardProps {
    worker: StaffMember;
    /** manage_system — visibility and stealth are behind it. */
    canManageSystem: boolean;
    /** view_action_logs — the «Журнал» tab (since 24.09.2026, «Р-16»). */
    canViewActionLogs: boolean;
    /** Whether the viewer may put a bundle on this person (`assign_roles`). */
    canAssignRoles: boolean;
    canOverrideAttendance: boolean;
    /** Whether the viewer holds register_workers — the right «Контакти» is behind. */
    canEditContacts: boolean;
    /** export_salary — whether «Оплати» is one of this card's tabs. */
    canSeePay: boolean;
    /**
     * view_production — whether «Сканування» is one of this card's tabs («З-8»).
     * Required like `canSeePay`: PeopleTab is the only caller, and a caller
     * that forgot it would hide the tab without a type error.
     */
    canViewProduction: boolean;
    /** correct_production — the «Сканування» rows open «Змінити виріб» («КЯ-14»). */
    canCorrectProduction?: boolean;
    /**
     * archive_workers — whether «Архівувати» is drawn. Without the right the
     * button only teased a 403 from the server. Since «Ш-3» it is the only
     * way off the roster: «Видалити» and `delete_workers` open nothing.
     */
    canArchive: boolean;
    viewerCode: string | null;
    viewerRole: string;
    /**
     * The viewer's own rank, as the server answered it («Л-2d», fix 8). Null
     * when the caller has no session in hand — the code lookup is the fallback.
     */
    viewerRank?: number | null;
    /**
     * Whether the stealth switches are live for this viewer, and the server's
     * own sentence when they are not («Л-2d», fix 4).
     */
    stealthGuard?: { editable: boolean; refusal: string | null } | null;
    liveAttendance: LiveAttendanceRow[];
    attDate: string;
    loadData: () => void;
    /** The person is finished with — archived, deleted, or simply closed. */
    onClosed: () => void;
}

type PersonTabId = 'data' | 'attendance' | 'output' | 'scans' | 'pay' | 'rights' | 'journal';

/**
 * «Стажування: з 12.08.2026, триває» — the trainee POST, dated («Е6»).
 *
 * The other axis entirely from «Оформлення» beside it: this one says what
 * somebody does, that one says how the office carries them, and they routinely
 * disagree. Null when the card has neither date, which is almost everybody —
 * a line reading «Стажування: —» on every packer in the plant would be a field
 * inventing a subject.
 *
 * An end without a start is a card from before these columns existed; it says
 * only what it knows rather than guessing a beginning.
 */
function internshipLine(startedOn?: string | null, endedOn?: string | null): string | null {
    if (!startedOn) {
        return endedOn ? `Стажування: завершено ${formatFullDate(endedOn)}` : null;
    }
    const from = `Стажування: з ${formatFullDate(startedOn)}`;
    return endedOn ? `${from} по ${formatFullDate(endedOn)}` : `${from}, триває`;
}

/**
 * One person, whole, as a page rather than a dialog.
 *
 * Everything about somebody used to be spread over three sections and a modal:
 * «Штат» registered them, «HR-календар» marked them, «Журнал» recorded what was
 * done to them, and their rights were behind a full-screen blur opened from a
 * roster in a fourth place. This is all of it in one card with five tabs.
 *
 * It shares `useWorkerDossier` with WorkerDossierModal, so the two frames
 * cannot disagree about who may hand out which bundle or what a save sends.
 * The parent gives this component a `key` of the worker id: switching people
 * must remount it, because the hook snapshots its subject on mount.
 */
export default function PersonCard({
    worker,
    canManageSystem,
    canViewActionLogs,
    canAssignRoles,
    canOverrideAttendance,
    canEditContacts,
    canSeePay,
    canViewProduction,
    canCorrectProduction = false,
    canArchive,
    viewerCode,
    viewerRole,
    viewerRank = null,
    stealthGuard = null,
    liveAttendance,
    attDate,
    loadData,
    onClosed,
}: PersonCardProps) {
    const d = useWorkerDossier({
        worker,
        canAssignRoles,
        canEditContacts,
        viewerCode,
        viewerRole,
        viewerRank,
        liveAttendance,
        attDate,
        loadData,
        onClose: onClosed,
        // The card is the page here, not a dialog over one. Deselecting the
        // person after a save that WORKED is how the card came to disappear on
        // saving, which is what the owner reported on 27.08.2026.
        closeOnSave: false,
    });

    // The list beside this card already names posts through the dictionary;
    // a header that answers `motalnyk` next to a row saying «Мотальник» reads
    // as two different posts.
    const specLabel = useSpecLabels();

    // Remembered across people on purpose, and NOT per person: a director
    // checking yesterday's attendance goes down a list doing the same thing to
    // each of them, and a tab that reset to «Дані» on every click would be one
    // extra click per person.
    const [storedTab, setTab] = usePersistentState<PersonTabId>('director_person_tab', 'data');

    const tabs: TabItem[] = [
        { id: 'data', label: 'Дані' },
        { id: 'attendance', label: 'Явка' },
        { id: 'output', label: 'Виробіток' },
        // Beside «Виробіток» because it is the other book of the same day:
        // what the stations recorded, where that one is what the foreman
        // wrote. Behind view_production, the right the production panel is.
        ...(canViewProduction ? [{ id: 'scans', label: 'Сканування' }] : []),
        // The same days as «Явка», read for money. Behind export_salary, like
        // the payroll workbook and the «Оплати» section of the panel.
        ...(canSeePay ? [{ id: 'pay', label: 'Оплати' }] : []),
        // Always built («Л-2d», fix 6). The matrix inside is still only for a
        // holder of `assign_roles`; the tab is there for everybody, because a
        // tab that silently goes missing on one card and not another is the
        // «rights read differently on different screens» complaint in tabs.
        { id: 'rights', label: 'Права' },
        // «Журнал» reads /admin/worker/:id/journal, which asks for
        // view_all_logs. The tab is drawn behind view_action_logs — the right
        // the plant-wide journal is behind since 24.09.2026 («Р-16») — so the
        // three journal readers open together, and who may read one person's
        // whole history stays the owner's decision rather than a consequence
        // of the endpoint being wider.
        ...(canViewActionLogs ? [{ id: 'journal', label: 'Журнал' }] : []),
    ];
    // The remembered tab may be one this viewer cannot see — «Права» is behind
    // assign_roles — so fall back rather than render an empty card.
    const activeTab: PersonTabId = tabs.some((t) => t.id === storedTab) ? storedTab : 'data';
    // The running internship's start, when it goes into the trial's own line
    // (the review of 18.10.2026): two lines both opening «Стажування:» read as two trials.
    const foldedStart =
        d.worker.trial && d.employmentKnown && !d.worker.internship_ended_on
            ? (d.worker.internship_started_on ?? null)
            : null;

    return (
        // `min-w-0`: the card is a grid item, and its automatic minimum is
        // the widest thing inside it. That is the person's own tablist —
        // «Дані Явка Виробіток Оплати Права Журнал» is 509px of `shrink-0`
        // buttons, and although the strip scrolls, the width still counted
        // here and dragged the whole «Люди» grid out to 567px on a 390px
        // phone. The strip scrolls; the card must be allowed to be narrow.
        <Card padding="md" className="flex min-w-0 flex-col gap-4">
            {/* Over the card rather than inside «Права»: the person whose
                password it is has to reach the keyboard themselves. */}
            {d.passwordFormOpen && (
                <DossierPasswordForm
                    fullName={d.worker.full_name}
                    onSubmit={d.changePassword}
                    isSaving={d.isChangingPassword}
                    onClose={d.closePasswordForm}
                />
            )}
            {/* «К-N6»: «Змінити посаду?» — decided in the hook, drawn here. */}
            {d.postChangeDialog}
            {/* «Ш-3»: «Архівувати …?» with its reason. */}
            {d.archiveDialog}

            <header className="flex flex-wrap items-baseline justify-between gap-x-4 gap-y-1">
                <h2 className="min-w-0 truncate text-lg font-semibold tracking-tight text-ink">
                    {d.worker.full_name}
                </h2>
                <span className="shrink-0 font-mono text-sm text-ink-muted">
                    № {d.worker.unique_code}
                </span>
                <p className="flex w-full flex-wrap items-center gap-2 text-sm text-ink-muted">
                    <span className="min-w-0 truncate">
                        {/* The badge names a bundle worn ON TOP of the post —
                            «Директор», «Бригадир». Wearing the post's own
                            bundle is the ordinary case and adds nothing. */}
                        {specLabel(d.worker.specialization) || 'Без посади'}
                        {d.roleBadge && ` · ${d.roleBadge}`}
                    </span>
                    {/* What the office filed, as SAVED — the Select on «Дані»
                        holds the pending answer, exactly as the post above
                        does. In the header because the other three tabs are
                        read with «Дані» closed, and the question «Оплати»
                        answers — «скільки ми йому винні» — is a different
                        question for somebody the plant does not employ on
                        paper. */}
                    {d.worker.employment_kind && (
                        <span className="flex shrink-0 items-center gap-1.5">
                            <Badge tone={EMPLOYMENT_TONE[d.worker.employment_kind]} size="sm">
                                {EMPLOYMENT_LABELS[d.worker.employment_kind]}
                            </Badge>
                            {/* Since when it has been THAT — the question
                                payroll asks, and one «офіційно» alone cannot
                                answer. Beside the badge rather than under it:
                                the date belongs to the word it dates. */}
                            {d.worker.employment_kind_since && (
                                <span className="text-xs">
                                    з {formatFullDate(d.worker.employment_kind_since)}
                                </span>
                            )}
                        </span>
                    )}
                    {/* Drawn on the same authority as «Оформлення», because the
                        server ships the columns together — see `employmentKnown`. */}
                    {d.employmentKnown &&
                        !foldedStart &&
                        (() => {
                            const line = internshipLine(
                                d.worker.internship_started_on,
                                d.worker.internship_ended_on,
                            );
                            return line ? <span className="shrink-0 text-xs">{line}</span> : null;
                        })()}
                    {/* «Э-4»: where the trial stands, for every viewer of the
                        card — a count of attendance marks, not an office
                        column, so it needs no EXPORT_SALARY. A running
                        internship's start folds into it, one line, not two. */}
                    {d.worker.trial && (
                        <span className="text-xs font-medium text-ink">
                            {trialLine(d.worker.trial, foldedStart)}
                        </span>
                    )}
                    {/* «Прохід» («ХК-3»): the door in the Hik-Connect portal.
                        Allowed to wrap — a refusal carries the portal's own
                        sentence, longer than a phone's width. */}
                    {(() => {
                        const line = doorLine(d.worker.door);
                        if (!line) return null;
                        const refused = d.worker.door?.status === 'failed';
                        return (
                            <span className={`min-w-0 text-xs ${refused ? 'text-danger' : ''}`}>
                                {line}
                            </span>
                        );
                    })()}
                </p>
            </header>

            {d.modalError && (
                <div
                    role="alert"
                    className="rounded-md border border-danger/30 bg-danger/15 p-3 text-sm font-semibold text-danger"
                >
                    {d.modalError}
                </div>
            )}

            <Tabs
                label="Про людину"
                tabs={tabs}
                active={activeTab}
                onChange={(id) => setTab(id as PersonTabId)}
            />

            <TabPanel id="data" active={activeTab}>
                <div className="flex flex-col gap-4">
                    {canEditContacts && <DossierPhoto workerId={d.worker.id} {...d.photo} />}

                    {/* Two fields side by side is 150px each on a phone,
                        and «Керівник зміни» does not fit in 150px. */}
                    <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
                        <Input
                            label="ID-код"
                            inputSize="sm"
                            className="font-semibold"
                            value={d.editData.unique_code}
                            onChange={(e) => d.patchEdit({ unique_code: e.target.value })}
                        />
                        <Select
                            label="Посада"
                            selectSize="sm"
                            className="font-semibold"
                            options={d.specOptions}
                            {...(d.currentIsManagement && {
                                hint: 'Керівну посаду призначає системна роль, а не довідник',
                            })}
                            value={d.editData.specialization || ''}
                            onChange={(e) => d.choosePost(e.target.value)}
                        />
                    </div>

                    {/* Its own row under the pair, not a third cell in it: the
                        two above are what a person is on the floor, this is
                        what the office does about it. Drawn only when the
                        server sent the column — see `employmentKnown`. */}
                    {d.employmentKnown && (
                        <Select
                            label="Оформлення"
                            selectSize="sm"
                            className="font-semibold"
                            placeholder="Не вказано"
                            options={EMPLOYMENT_OPTIONS}
                            value={d.editData.employment_kind ?? ''}
                            onChange={(e) =>
                                d.chooseEmployment(
                                    (e.target.value || null) as EmploymentKind | null,
                                )
                            }
                            {...(d.employmentHint && { hint: d.employmentHint })}
                        />
                    )}

                    {canEditContacts && <DossierContacts {...d.contacts} />}
                    {canEditContacts && <DossierStationPin workerId={d.worker.id} />}
                    {canEditContacts && (
                        <DossierBadge workerId={d.worker.id} fullName={d.worker.full_name} />
                    )}
                    {/* «К-N15»: draws itself only for a holder of `view_as_other`. */}
                    <DossierViewAs
                        workerId={d.worker.id}
                        workerRole={d.worker.system_role}
                        workerRank={d.worker.role_rank ?? null}
                        viewerRole={viewerRole}
                    />
                    {canManageSystem && (
                        <DossierVisibility
                            form={d.editData}
                            onChange={d.patchEdit}
                            guard={stealthGuard}
                        />
                    )}

                    {/* «Зберегти» saves the card: this tab, and the two card
                        switches «Права» draws since «Ч-2» (which offers its own
                        «Зберегти» while one is unsaved). The rights there are
                        immediate mutations, and always were. */}
                    <div className="flex flex-wrap gap-3 border-t border-line pt-4">
                        <Button
                            variant="primary"
                            className="flex-[2]"
                            onClick={d.handleSaveWorker}
                            isLoading={d.isSaving}
                            disabled={d.isArchiving}
                        >
                            <Save size={16} aria-hidden="true" />
                            Зберегти
                        </Button>
                        {canArchive && (
                            <Button
                                variant="secondary"
                                className="flex-1"
                                disabled={d.isFounder || d.isSaving}
                                isLoading={d.isArchiving}
                                onClick={d.handleArchiveWorker}
                            >
                                {d.isFounder ? (
                                    'Творець'
                                ) : (
                                    <>
                                        <Archive size={16} aria-hidden="true" />
                                        Архівувати
                                    </>
                                )}
                            </Button>
                        )}
                    </div>
                </div>
            </TabPanel>

            <TabPanel id="attendance" active={activeTab}>
                <DossierAttendance
                    record={d.activeAttRecord}
                    history={d.attHistory}
                    attDate={attDate}
                    canOverride={canOverrideAttendance && !d.ownHoursLocked}
                    onRefresh={d.refreshMarks}
                    onReset={() => void d.handleResetAttendance()}
                    isResetting={d.isResetting}
                    draft={d.overrideData}
                    setDraft={d.setOverrideData}
                    onSubmitOverride={d.handleOverrideSubmit}
                    onPickVariant={d.handlePickVariant}
                    isSubmitting={d.isOverriding}
                    door={<DossierDoorLine workerId={d.worker.id} day={attDate} />}
                />
            </TabPanel>

            <TabPanel id="output" active={activeTab}>
                <PersonOutput
                    workerId={d.worker.id}
                    attDate={attDate}
                    printedToday={d.worker.today_total}
                    isToday={attDate === todayLocalISO()}
                />
            </TabPanel>

            {canViewProduction && (
                <TabPanel id="scans" active={activeTab}>
                    <PersonDayTimeline
                        workerId={d.worker.id}
                        attDate={attDate}
                        canCorrect={canCorrectProduction}
                    />
                </TabPanel>
            )}

            {canSeePay && (
                <TabPanel id="pay" active={activeTab}>
                    <WorkerPaymentsPanel
                        workerId={d.worker.id}
                        canPay={canSeePay}
                        canOverride={canOverrideAttendance && !d.ownHoursLocked}
                    />
                </TabPanel>
            )}

            <TabPanel id="rights" active={activeTab}>
                {canAssignRoles ? (
                    <DossierRights
                        workerId={d.worker.id}
                        isSelf={d.isSelf}
                        wearsPostBundle={d.wearsPostBundle}
                        onChangePassword={d.openPasswordForm}
                        canResetPassword={d.canResetPassword}
                        onResetPassword={() => void d.handleResetPassword()}
                        isResettingPassword={d.isResettingPassword}
                        canReopenFirstPassword={d.canReopenFirstPassword}
                        canOpenTablet={d.canOpenTablet}
                        onReopenFirstPassword={d.reopenFirstPassword}
                        isReopeningFirstPassword={d.isReopeningFirstPassword}
                        firstPasswordCode={d.firstPasswordCode}
                        // The server's gate: `manage_system` and the reset's rank.
                        canClearTelegram={canManageSystem && d.canResetPassword}
                        onClearTelegram={() => void d.handleClearTelegram()}
                        isClearingTelegram={d.isClearingTelegram}
                        // «Ч-2»: the card's two switches moved here from
                        // «Дані», behind the same `manage_system` line.
                        flags={canManageSystem ? d.flags : null}
                    />
                ) : (
                    <>
                        <EmptyState
                            icon={<ShieldOff size={20} aria-hidden="true" />}
                            title="Права цієї людини змінює не ви"
                            description={RIGHTS_TAB_REFUSAL}
                        />
                        {canManageSystem && <DossierFlagsBlock flags={d.flags} />}
                    </>
                )}
            </TabPanel>

            <TabPanel id="journal" active={activeTab}>
                <PersonJournal workerId={d.worker.id} />
            </TabPanel>
        </Card>
    );
}
