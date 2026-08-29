import { Archive, Save, Trash2 } from 'lucide-react';

import type { StaffMember } from '@/api/admin.api';
import type { LiveAttendanceRow } from '@/api/director.api';
import {
    BlockingOverlay,
    Button,
    Card,
    Input,
    Select,
    TabPanel,
    Tabs,
    type TabItem,
} from '@/components/ui';
import DossierAttendance from '@/features/control-panel/sections/dossier/DossierAttendance';
import DossierContacts from '@/features/control-panel/sections/dossier/DossierContacts';
import DossierPhoto from '@/features/control-panel/sections/dossier/DossierPhoto';
import DossierPanelAccess from '@/features/control-panel/sections/dossier/DossierPanelAccess';
import DossierPasswordForm from '@/features/control-panel/sections/dossier/DossierPasswordForm';
import DossierRights from '@/features/control-panel/sections/dossier/DossierRights';
import DossierVisibility from '@/features/control-panel/sections/dossier/DossierVisibility';
import { useWorkerDossier } from '@/features/control-panel/sections/dossier/useWorkerDossier';
import PersonJournal from '@/features/control-panel/sections/people/PersonJournal';
import PersonOutput from '@/features/control-panel/sections/people/PersonOutput';
import WorkerPaymentsPanel from '@/features/control-panel/sections/payments/WorkerPaymentsPanel';
import { usePersistentState } from '@/hooks/usePersistentState';
import { todayLocalISO } from '@/lib/date';
import { getRoleLabel } from '@/lib/roles';

interface PersonCardProps {
    worker: StaffMember;
    canGrantElite: boolean;
    /** Whether the viewer may put a bundle on this person (`assign_roles`). */
    canAssignRoles: boolean;
    canOverrideAttendance: boolean;
    /** Whether the viewer holds register_workers — the right «Контакти» is behind. */
    canEditContacts: boolean;
    /** export_salary — whether «Оплати» is one of this card's tabs. */
    canSeePay: boolean;
    /**
     * archive_workers — whether «В архів» is drawn. Without the right the
     * button only teased a 403 from the server. Split from `canDelete` in
     * batch «Г5»: HR archives leavers but may not delete a row.
     */
    canArchive: boolean;
    /** delete_workers — whether «Видалити» is drawn. */
    canDelete: boolean;
    viewerCode: string | null;
    viewerRole: string;
    liveAttendance: LiveAttendanceRow[];
    attDate: string;
    loadData: () => void;
    /** The person is finished with — archived, deleted, or simply closed. */
    onClosed: () => void;
}

type PersonTabId = 'data' | 'attendance' | 'output' | 'pay' | 'rights' | 'journal';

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
    canGrantElite,
    canAssignRoles,
    canOverrideAttendance,
    canEditContacts,
    canSeePay,
    canArchive,
    canDelete,
    viewerCode,
    viewerRole,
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
        liveAttendance,
        attDate,
        loadData,
        onClose: onClosed,
        // The card is the page here, not a dialog over one. Deselecting the
        // person after a save that WORKED is how the card came to disappear on
        // saving, which is what the owner reported on 27.08.2026.
        closeOnSave: false,
    });

    // Remembered across people on purpose, and NOT per person: a director
    // checking yesterday's attendance goes down a list doing the same thing to
    // each of them, and a tab that reset to «Дані» on every click would be one
    // extra click per person.
    const [storedTab, setTab] = usePersistentState<PersonTabId>('director_person_tab', 'data');

    const tabs: TabItem[] = [
        { id: 'data', label: 'Дані' },
        { id: 'attendance', label: 'Явка' },
        { id: 'output', label: 'Виробіток' },
        // The same days as «Явка», read for money. Behind export_salary, like
        // the payroll workbook and the «Оплати» section of the panel.
        ...(canSeePay ? [{ id: 'pay', label: 'Оплати' }] : []),
        // See WorkerDossierModal: the tab opens on either right, and each
        // block inside it is then gated on its own.
        ...(canAssignRoles || canGrantElite ? [{ id: 'rights', label: 'Права' }] : []),
        // «Журнал» reads /director/action-logs, which asks for manage_system
        // since the audit (L-1) — the same flag «Права» is behind.
        ...(canGrantElite ? [{ id: 'journal', label: 'Журнал' }] : []),
    ];
    // The remembered tab may be one this viewer cannot see — «Права» is behind
    // manage_system — so fall back rather than render an empty card.
    const activeTab: PersonTabId = tabs.some((t) => t.id === storedTab) ? storedTab : 'data';

    if (d.isRefreshingSession) {
        return (
            <BlockingOverlay
                label="Оновлюємо ваші права…"
                hint="Роль змінено. Панель перечитує дані — це займе кілька секунд."
            />
        );
    }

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

            <header className="flex flex-wrap items-baseline justify-between gap-x-4 gap-y-1">
                <h2 className="min-w-0 truncate text-lg font-semibold tracking-tight text-ink">
                    {d.worker.full_name}
                </h2>
                <span className="shrink-0 font-mono text-sm text-ink-muted">
                    № {d.worker.unique_code}
                </span>
                <p className="w-full text-sm text-ink-muted">
                    {getRoleLabel(d.worker.specialization) || 'Без посади'} ·{' '}
                    {d.roleLabelOf(d.worker.system_role)}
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
                            onChange={(e) => d.patchEdit({ specialization: e.target.value })}
                        />
                    </div>

                    {canEditContacts && <DossierContacts {...d.contacts} />}
                    {canGrantElite && (
                        <DossierVisibility form={d.editData} onChange={d.patchEdit} />
                    )}

                    {/* «Зберегти» covers this tab and only this tab: the rights
                        below are immediate mutations, and always were — there
                        is nothing on «Права» waiting to be saved. */}
                    <div className="flex flex-wrap gap-3 border-t border-line pt-4">
                        <Button
                            variant="primary"
                            className="flex-[2]"
                            onClick={d.handleSaveWorker}
                            isLoading={d.isSaving}
                            disabled={d.removingMode !== null}
                        >
                            <Save size={16} aria-hidden="true" />
                            Зберегти
                        </Button>
                        {canArchive && (
                            <Button
                                variant="secondary"
                                className="flex-1"
                                disabled={d.isFounder || d.isSaving}
                                isLoading={d.removingMode === 'archive'}
                                onClick={d.handleArchiveWorker}
                            >
                                <Archive size={16} aria-hidden="true" />В архів
                            </Button>
                        )}
                        {canDelete && (
                            <Button
                                variant="danger"
                                className="flex-1"
                                disabled={d.isFounder || d.isSaving}
                                isLoading={d.removingMode === 'delete'}
                                onClick={d.handleDeleteWorker}
                            >
                                {d.isFounder ? (
                                    'Творець'
                                ) : (
                                    <>
                                        <Trash2 size={16} aria-hidden="true" />
                                        Видалити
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
                    canOverride={canOverrideAttendance}
                    onRefresh={d.refreshMarks}
                    onReset={() => void d.handleResetAttendance()}
                    isResetting={d.isResetting}
                    draft={d.overrideData}
                    setDraft={d.setOverrideData}
                    onSubmitOverride={d.handleOverrideSubmit}
                    isSubmitting={d.isOverriding}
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

            {canSeePay && (
                <TabPanel id="pay" active={activeTab}>
                    <WorkerPaymentsPanel
                        workerId={d.worker.id}
                        canPay={canSeePay}
                        canOverride={canOverrideAttendance}
                    />
                </TabPanel>
            )}

            {(canAssignRoles || canGrantElite) && (
                <TabPanel id="rights" active={activeTab}>
                    <div className="flex flex-col gap-4">
                        {canAssignRoles && (
                            <DossierRights
                                roleCode={d.worker.system_role}
                                formSpecialization={d.editData.specialization}
                                isSelf={d.isSelf}
                                canChangeRole={d.canChangeRole}
                                postBundleCode={d.postBundleCode}
                                rightsMatchPost={d.rightsMatchPost}
                                canApplyPostBundle={d.canApplyPostBundle}
                                roleLabelOf={d.roleLabelOf}
                                roleOptions={d.roleOptions}
                                showOtherRights={d.showOtherRights}
                                onToggleOtherRights={d.toggleOtherRights}
                                onRoleChange={(code) => void d.handleRoleChange(code)}
                                isRoleChanging={d.isChangingRole}
                                signsInWithPassword={d.signsInWithPassword}
                                onChangePassword={d.openPasswordForm}
                                canResetPassword={d.canResetPassword}
                                onResetPassword={() => void d.handleResetPassword()}
                                isResettingPassword={d.isResettingPassword}
                            />
                        )}
                        {canGrantElite && (
                            <DossierPanelAccess
                                roleCode={d.worker.system_role}
                                roleLabel={d.roleLabelOf(d.worker.system_role)}
                                isElite={Boolean(d.worker.is_elite)}
                                panelAccessFromRole={d.panelAccessFromRole}
                                onChange={d.setElite}
                                isPending={d.isSettingElite}
                            />
                        )}
                    </div>
                </TabPanel>
            )}

            <TabPanel id="journal" active={activeTab}>
                <PersonJournal fullName={d.worker.full_name} />
            </TabPanel>
        </Card>
    );
}
