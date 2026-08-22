import { Archive, FileText, Save, Trash2 } from 'lucide-react';

import type { StaffMember } from '@/api/admin.api';
import type { LiveAttendanceRow, ShiftLiveStatus } from '@/api/director.api';
import { BlockingOverlay, Button, Input, Modal, Select } from '@/components/ui';
import { shortenName } from '@/features/control-panel/sections/director.utils';
import DossierAttendance from '@/features/control-panel/sections/dossier/DossierAttendance';
import DossierFinances from '@/features/control-panel/sections/dossier/DossierFinances';
import DossierPanelAccess from '@/features/control-panel/sections/dossier/DossierPanelAccess';
import DossierPasswordStep from '@/features/control-panel/sections/dossier/DossierPasswordStep';
import DossierRights from '@/features/control-panel/sections/dossier/DossierRights';
import DossierVisibility from '@/features/control-panel/sections/dossier/DossierVisibility';
import { useWorkerDossier } from '@/features/control-panel/sections/dossier/useWorkerDossier';

interface WorkerDossierModalProps {
    worker: StaffMember;
    /** Whether the viewer holds manage_system — only they may flip the elite switch. */
    canGrantElite: boolean;
    /**
     * Whether the viewer holds `override_attendance`.
     *
     * Correcting somebody else's day used to follow from being able to READ
     * the calendar, which every foreman can — so the two controls below were
     * drawn for a foreman who could then use them. The server refuses them now
     * (batch 19); this keeps the panel from offering a button that 403s.
     */
    canOverrideAttendance: boolean;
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

/**
 * One person, over a full-screen blur.
 *
 * The frame only: every rule, query and mutation lives in `useWorkerDossier`,
 * and every block is a component from `dossier/`. «Люди» draws the same subject
 * as a page instead of a dialog, from the same hook — which is the point of the
 * hook, and the reason nothing here decides anything.
 */
export default function WorkerDossierModal({
    worker,
    canGrantElite,
    canOverrideAttendance,
    viewerCode,
    viewerRole,
    onClose,
    loadData,
    liveAttendance,
    attDate,
}: WorkerDossierModalProps) {
    const d = useWorkerDossier({
        worker,
        canGrantElite,
        viewerCode,
        viewerRole,
        liveAttendance,
        attDate,
        loadData,
        onClose,
    });

    // Three buttons rather than two, because «прибрати людину» is two different
    // acts and the owner asked for the choice at the moment of pressing
    // (20.08.2026). The archive is the calm one and sits in the middle; the
    // irreversible one keeps its red and its place at the edge.
    const footer = (
        <div className="flex w-full gap-3">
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
            <Button
                variant="secondary"
                className="flex-1"
                disabled={d.isFounder || d.isSaving}
                isLoading={d.removingMode === 'archive'}
                onClick={d.handleArchiveWorker}
            >
                <Archive size={16} aria-hidden="true" />В архів
            </Button>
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

    // The password half of a promotion. Its own screen rather than a section
    // buried in the dossier, because until it is done the promotion does not
    // work: the person holds a role that signs in with a password and has none.
    if (d.needsPassword || d.tempPassword) {
        return (
            <DossierPasswordStep
                fullName={d.worker.full_name}
                tempPassword={d.tempPassword}
                onIssue={() => void d.handleIssuePassword()}
                isIssuing={d.isIssuingPassword}
                onClose={d.closePasswordStep}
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
            footer={footer}
        >
            {d.modalError && (
                <div
                    role="alert"
                    className="bg-danger/15 text-danger p-3 rounded-md mb-4 border border-danger/30 text-sm font-semibold"
                >
                    {d.modalError}
                </div>
            )}

            <div className="grid grid-cols-2 gap-4 mb-6">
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
                    // Answers the question the label used to raise instead of
                    // settle: the post is not broken, it is a management one,
                    // and management is granted below — not from this list.
                    // Spread, not `hint={... : undefined}` — the tsconfig sets
                    // exactOptionalPropertyTypes, so an explicit undefined is
                    // not the same as an absent prop.
                    {...(d.currentIsManagement && {
                        hint: 'Керівну посаду призначає системна роль, а не довідник',
                    })}
                    value={d.editData.specialization || ''}
                    onChange={(e) => d.patchEdit({ specialization: e.target.value })}
                />
            </div>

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

            {d.canSeeRates && <DossierFinances form={d.editData} onChange={d.patchEdit} />}

            {canGrantElite && <DossierVisibility form={d.editData} onChange={d.patchEdit} />}

            {canGrantElite && (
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
                    onIssuePassword={() => void d.handleIssuePassword()}
                    isIssuingPassword={d.isIssuingPassword}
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
        </Modal>
    );
}
