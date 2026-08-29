import { Archive, FileText, Save, Trash2 } from 'lucide-react';

import type { StaffMember } from '@/api/admin.api';
import type { LiveAttendanceRow, ShiftLiveStatus } from '@/api/director.api';
import {
    BlockingOverlay,
    Button,
    Input,
    Modal,
    Select,
    TabPanel,
    Tabs,
    type TabItem,
} from '@/components/ui';
import { shortenName } from '@/features/control-panel/sections/director.utils';
import DossierAttendance from '@/features/control-panel/sections/dossier/DossierAttendance';
import DossierContacts from '@/features/control-panel/sections/dossier/DossierContacts';
import DossierPhoto from '@/features/control-panel/sections/dossier/DossierPhoto';
import DossierPanelAccess from '@/features/control-panel/sections/dossier/DossierPanelAccess';
import DossierPasswordForm from '@/features/control-panel/sections/dossier/DossierPasswordForm';
import DossierRights from '@/features/control-panel/sections/dossier/DossierRights';
import DossierVisibility from '@/features/control-panel/sections/dossier/DossierVisibility';
import { useWorkerDossier } from '@/features/control-panel/sections/dossier/useWorkerDossier';
import WorkerPaymentsPanel from '@/features/control-panel/sections/payments/WorkerPaymentsPanel';
import { usePersistentState } from '@/hooks/usePersistentState';
import { digitsOnly } from '@/lib/validators';

interface WorkerDossierModalProps {
    worker: StaffMember;
    /** Whether the viewer holds manage_system — only they may flip the elite switch. */
    canGrantElite: boolean;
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
     * Whether the viewer holds `archive_workers` — «В архів» only. Both
     * buttons used to be drawn for everyone who could open the dossier and
     * let the server 403 — a control that only teases a refusal is not a
     * control. The two rights split in batch «Г5»: HR archives leavers but
     * may not delete a row, so each button reads its own right.
     */
    canArchive: boolean;
    /** Whether the viewer holds `delete_workers` — «Видалити» only. */
    canDelete: boolean;
    /** The viewer's own payroll number — a dossier may be their own. */
    viewerCode: string | null;
    /** The viewer's own system role: it decides which roles the Select offers. */
    viewerRole: string;
    onClose: () => void;
    loadData: () => void;
    liveAttendance: LiveAttendanceRow[];
    liveShifts: ShiftLiveStatus[];
    /** The dashboard's selected date — «Скинути явку» acts on this day. */
    attDate: string;
}

type DossierTabId = 'data' | 'attendance' | 'pay' | 'rights';

/**
 * One person, over a full-screen blur.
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
 */
export default function WorkerDossierModal({
    worker,
    canGrantElite,
    canAssignRoles,
    canEditContacts,
    canOverrideAttendance,
    canSeePay,
    canArchive,
    canDelete,
    viewerCode,
    viewerRole,
    onClose,
    loadData,
    liveAttendance,
    attDate,
}: WorkerDossierModalProps) {
    const d = useWorkerDossier({
        worker,
        canAssignRoles,
        canEditContacts,
        viewerCode,
        viewerRole,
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
        // «Оплати» sits next to «Явка» because it is the same days read for
        // money instead of for hours, and because the question it answers —
        // «скільки ми йому винні» — is asked with the card already open.
        ...(canSeePay ? [{ id: 'pay', label: 'Оплати' }] : []),
        // Either right opens the tab; what is INSIDE it is then decided
        // right by right. An HR manager gets the bundle Select and no
        // elite switch; a bundle holding manage_system without
        // assign_roles gets the switch and no Select.
        ...(canAssignRoles || canGrantElite ? [{ id: 'rights', label: 'Права' }] : []),
    ];
    // The remembered tab may be one this viewer cannot see — «Права» is behind
    // manage_system — so fall back rather than open on an empty dialog.
    const activeTab: DossierTabId = tabs.some((t) => t.id === storedTab) ? storedTab : 'data';

    // Three buttons rather than two, because «прибрати людину» is two different
    // acts and the owner asked for the choice at the moment of pressing
    // (20.08.2026). The archive is the calm one and sits in the middle; the
    // irreversible one keeps its red and its place at the edge. They cover
    // «Дані» and only «Дані»: the rights are immediate mutations, and there is
    // nothing on that tab waiting to be saved.
    const actions = (
        <div className="flex w-full flex-wrap gap-3 border-t border-line pt-4">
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
    );

    if (d.isRefreshingSession) {
        return (
            <BlockingOverlay
                label="Оновлюємо ваші права…"
                hint="Роль змінено. Панель перечитує дані — це займе кілька секунд."
            />
        );
    }

    // Over the dossier rather than beside it: the person whose password it is
    // has to reach the keyboard, and everything behind this form is theirs to
    // read anyway.
    if (d.passwordFormOpen) {
        return (
            <DossierPasswordForm
                fullName={d.worker.full_name}
                onSubmit={d.changePassword}
                isSaving={d.isChangingPassword}
                onClose={d.closePasswordForm}
            />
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
            {d.modalError && (
                <div
                    role="alert"
                    className="bg-danger/15 text-danger p-3 rounded-md mb-4 border border-danger/30 text-sm font-semibold"
                >
                    {d.modalError}
                </div>
            )}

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
                            onChange={(e) => d.patchEdit({ specialization: e.target.value })}
                        />
                    </div>

                    {canEditContacts && <DossierContacts {...d.contacts} />}

                    {canGrantElite && (
                        <DossierVisibility form={d.editData} onChange={d.patchEdit} />
                    )}

                    {actions}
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
        </Modal>
    );
}
