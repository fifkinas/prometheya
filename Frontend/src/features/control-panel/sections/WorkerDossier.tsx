import { Archive, FileText, Save, ShieldOff } from 'lucide-react';

import type { StaffMember } from '@/api/admin.api';
import type { LiveAttendanceRow, ShiftLiveStatus } from '@/api/director.api';
import {
    Button,
    EmptyState,
    Input,
    Modal,
    Select,
    TabPanel,
    Tabs,
    type TabItem,
} from '@/components/ui';
import { shortenName } from '@/features/control-panel/sections/director.utils';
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
import WorkerPaymentsPanel from '@/features/control-panel/sections/payments/WorkerPaymentsPanel';
import PersonDayTimeline from '@/features/control-panel/sections/people/PersonDayTimeline';
import { usePersistentState } from '@/hooks/usePersistentState';
import { EMPLOYMENT_OPTIONS, type EmploymentKind } from '@/lib/employment';
import { digitsOnly } from '@/lib/validators';

export interface WorkerDossierProps {
    worker: StaffMember;
    /** Whether the viewer holds manage_system — visibility and stealth are theirs. */
    canManageSystem: boolean;
    /** Whether the viewer may put a bundle on this person (`assign_roles`). */
    canAssignRoles: boolean;
    /** Whether the viewer holds register_workers — the right «Контакти» is behind. */
    canEditContacts: boolean;
    /**
     * Whether the viewer holds `override_attendance`.
     *
     * Correcting somebody else's day used to follow from being able to READ
     * the calendar, which every foreman can — so the two controls below were
     * drawn for a foreman who could then use them. The server refuses them now
     * (batch 19); this keeps the panel from offering a button that 403s.
     */
    canOverrideAttendance: boolean;
    /**
     * Whether the viewer holds `export_salary` — the right the «Оплати» tab
     * and the payroll workbook share.
     */
    canSeePay: boolean;
    /**
     * Whether the viewer holds `view_production` — the «Сканування» tab,
     * mirrored from «Люди» («З-8»).
     */
    canViewProduction: boolean;
    /** correct_production — the «Сканування» rows open «Змінити виріб» («КЯ-14»). */
    canCorrectProduction?: boolean;
    /**
     * Whether the viewer holds `archive_workers` — «Архівувати». The button
     * used to be drawn for everyone who could open the dossier and let the
     * server 403 — a control that only teases a refusal is not a control.
     * Since «Ш-3» it is the only way off the roster: «Видалити» and the
     * `delete_workers` right behind it open nothing any more.
     */
    canArchive: boolean;
    /** The viewer's own payroll number — a dossier may be their own. */
    viewerCode: string | null;
    /** The viewer's own system role: it decides which roles the Select offers. */
    viewerRole: string;
    /**
     * The viewer's own rank, as the server answered it («Л-2d», fix 8). Null
     * when the caller has no session in hand — the code lookup is the fallback.
     */
    viewerRank?: number | null;
    /**
     * Whether the stealth switches are live for this viewer, and the sentence
     * to show when they are not — the server's own, so the greyed control and
     * the refusal behind it cannot say two different things («Л-2d», fix 4).
     */
    stealthGuard?: { editable: boolean; refusal: string | null } | null;
    onClose: () => void;
    loadData: () => void;
    liveAttendance: LiveAttendanceRow[];
    liveShifts: ShiftLiveStatus[];
    /** The dashboard's selected date — «Скинути явку» acts on this day. */
    attDate: string;
    /**
     * «Р-27» pass 3: `modal` is the dossier over a full-screen dim (the roster's
     * door, `WorkerDossierModal`); `page` is the same body under the person
     * card on `/panel/people/:id`, with no dialog around it.
     */
    frame?: 'modal' | 'page';
}

type DossierTabId = 'data' | 'attendance' | 'scans' | 'pay' | 'rights';

/**
 * One person's dossier: the body the roster's dialog and the person page share.
 *
 * The frame only: every rule, query and mutation lives in `useWorkerDossier`,
 * and every block is a component from `dossier/`. «Люди» draws the same subject
 * as a page instead of a dialog, from the same hook — which is the point of the
 * hook, and the reason nothing here decides anything.
 *
 * Three tabs, the same three «Люди» opens with, because the dossier had grown
 * into one column a reader had to scroll past finances and stealth to reach the
 * attendance correction they came for. The tabs are also what made room for the
 * contacts the owner could not find (25.08.2026).
 *
 * Since «Р-27» pass 3 the body is this component and the dialog is `frame`:
 * `WorkerDossierModal` passes `modal`, the person page passes `page`, and every
 * tab works the same way in both.
 */
export default function WorkerDossier({
    worker,
    canManageSystem,
    canAssignRoles,
    canEditContacts,
    canOverrideAttendance,
    canSeePay,
    canViewProduction,
    canCorrectProduction = false,
    canArchive,
    viewerCode,
    viewerRole,
    viewerRank = null,
    stealthGuard = null,
    onClose,
    loadData,
    liveAttendance,
    attDate,
    frame = 'modal',
}: WorkerDossierProps) {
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
        onClose,
    });

    // Remembered across people, and not per person: a director going down a
    // list does the same thing to each of them, and a tab that reset on every
    // open would be one extra click per person. The same reasoning — and the
    // same fallback below — as «Люди».
    const [storedTab, setTab] = usePersistentState<DossierTabId>('director_dossier_tab', 'data');

    const tabs: TabItem[] = [
        { id: 'data', label: 'Дані' },
        { id: 'attendance', label: 'Явка' },
        // The stations' record of the day, as on «Люди» («З-8»).
        ...(canViewProduction ? [{ id: 'scans', label: 'Сканування' }] : []),
        // «Оплати» sits next to «Явка» because it is the same days read for
        // money instead of for hours, and because the question it answers —
        // «скільки ми йому винні» — is asked with the card already open.
        ...(canSeePay ? [{ id: 'pay', label: 'Оплати' }] : []),
        // Always built («Л-2d», fix 6). Since D1 the tab is the personal-rights
        // matrix, and it used to appear only for `assign_roles` — so a reader
        // who came to answer «чому він цього не бачить» found four tabs on one
        // card and five on another, with nothing saying why. It is drawn for
        // everybody and says whose right it is; the matrix inside is still only
        // for the holder.
        { id: 'rights', label: 'Права' },
    ];
    // The remembered tab may be one this viewer cannot see — «Оплати» is behind
    // `export_salary` and «Сканування» behind `view_production` — so fall back
    // rather than open on an empty dialog.
    const activeTab: DossierTabId = tabs.some((t) => t.id === storedTab) ? storedTab : 'data';

    // Three buttons rather than two, because «прибрати людину» is two different
    // acts and the owner asked for the choice at the moment of pressing
    // (20.08.2026). The archive is the calm one and sits in the middle; the
    // irreversible one keeps its red and its place at the edge. They sit on
    // «Дані»: the rights are immediate mutations, and the two card switches
    // «Права» draws since «Ч-2» carry their own «Зберегти» there.
    const actions = (
        <div className="flex w-full flex-wrap gap-3 border-t border-line pt-4">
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
    );

    // Over the dossier rather than beside it: the person whose password it is
    // has to reach the keyboard, and everything behind this form is theirs to
    // read anyway.
    const passwordForm = (
        <DossierPasswordForm
            fullName={d.worker.full_name}
            onSubmit={d.changePassword}
            isSaving={d.isChangingPassword}
            onClose={d.closePasswordForm}
        />
    );
    if (frame === 'modal' && d.passwordFormOpen) return passwordForm;

    const body = (
        <>
            {d.modalError && (
                <div
                    role="alert"
                    className="bg-danger/15 text-danger p-3 rounded-md mb-4 border border-danger/30 text-sm font-semibold"
                >
                    {d.modalError}
                </div>
            )}
            {/* «К-N6»: «Змінити посаду?» — decided in the hook, drawn here. */}
            {d.postChangeDialog}
            {/* «Ш-3»: «Архівувати …?» with its reason. */}
            {d.archiveDialog}

            <Tabs
                tabs={tabs}
                active={activeTab}
                onChange={(id) => setTab(id as DossierTabId)}
                className="mb-4"
            />

            <TabPanel id="data" active={activeTab}>
                <div className="flex flex-col gap-4">
                    {canEditContacts && <DossierPhoto workerId={d.worker.id} {...d.photo} />}

                    <div className="grid grid-cols-2 gap-4">
                        <Input
                            label="ID-код"
                            inputSize="sm"
                            className="font-semibold"
                            value={d.editData.unique_code}
                            error={d.codeError || undefined}
                            onChange={(e) =>
                                d.patchEdit({ unique_code: digitsOnly(e.target.value) })
                            }
                        />
                        <Select
                            label="Посада"
                            selectSize="sm"
                            className="font-semibold"
                            options={d.specOptions}
                            // Answers the question the label used to raise
                            // instead of settle: the post is not broken, it is
                            // a management one, and management is granted on
                            // «Права» — not from this list. Spread, not
                            // `hint={... : undefined}` — the tsconfig sets
                            // exactOptionalPropertyTypes, so an explicit
                            // undefined is not the same as an absent prop.
                            {...(d.currentIsManagement && {
                                hint: 'Керівну посаду призначає системна роль, а не довідник',
                            })}
                            value={d.editData.specialization || ''}
                            onChange={(e) => d.choosePost(e.target.value)}
                        />
                    </div>

                    {/* Full width rather than a third cell in the grid above:
                        the two fields there are what a person IS on the floor,
                        this is what the office does about it, and «Неофіційно»
                        in a 150px column wraps its own label. */}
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

                    {actions}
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
        </>
    );

    // On the page the dossier stays drawn under the password form: the page is
    // the person, and the form is a dialog over it rather than instead of it.
    if (frame === 'page') {
        return (
            <>
                {body}
                {d.passwordFormOpen && passwordForm}
            </>
        );
    }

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
                    <span className="text-accent-text">{shortenName(d.worker.full_name)}</span>
                </span>
            }
        >
            {body}
        </Modal>
    );
}
