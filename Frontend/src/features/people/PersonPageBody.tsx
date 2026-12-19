import { useId, useState, type ReactNode } from 'react';
import { Archive, Merge, Save, ShieldOff, Trash2 } from 'lucide-react';

import type { StaffMember } from '@/api/admin.api';
import type { LiveAttendanceRow } from '@/api/director.api';
import {
    Badge,
    Button,
    Card,
    DateField,
    EmptyState,
    Input,
    Select,
    type TabItem,
    TabPanel,
    Tabs,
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
import { usePanelDay } from '@/features/panel/panelDay';
import { doorLine } from '@/features/staff/doorLine';
import MergePickerModal from '@/features/staff/MergePickerModal';
import MergeWorkersModal from '@/features/staff/MergeWorkersModal';
import RemoveEmptyDialog from '@/features/staff/RemoveEmptyDialog';
import SimilarPeopleNotice from '@/features/staff/SimilarPeopleNotice';
import { usePersistentState } from '@/hooks/usePersistentState';
import { formatFullDate, hasStarted, todayLocalISO } from '@/lib/date';
import { trialLine } from '@/lib/trialProgress';
import {
    EMPLOYMENT_LABELS,
    EMPLOYMENT_OPTIONS,
    EMPLOYMENT_SINCE_HINTS,
    EMPLOYMENT_SINCE_LABELS,
    EMPLOYMENT_TONE,
    withFloorLine,
    type EmploymentKind,
} from '@/lib/employment';
import { useSpecLabels } from '@/features/staff/useSpecLabels';

interface PersonPageBodyProps {
    worker: StaffMember;
    /** manage_system — visibility and stealth are behind it. */
    canManageSystem: boolean;
    /**
     * The «Журнал» tab: view_all_logs and either journal right, the gate of
     * `/admin/worker/:id/journal` («Ж-14», 18.12.2026; view_action_logs alone
     * since «Р-16»).
     */
    canReadJournal: boolean;
    /** Whether the viewer may put a bundle on this person (`assign_roles`). */
    canAssignRoles: boolean;
    canOverrideAttendance: boolean;
    /** Whether the viewer holds register_workers — the right «Контакти» is behind. */
    canEditContacts: boolean;
    /**
     * «Пароль для входу за столом» and «Бейдж для входу за столом»:
     * register_workers and the panel's door (owner, 19.12.2026: not HR's).
     * Absent — the same as canEditContacts.
     */
    canSetTableSignIn?: boolean;
    /** export_salary — whether «Оплати» is one of this card's tabs. */
    canSeePay: boolean;
    /**
     * manage_pay_rates («БХ-2a») — whether the «Ставка» block on «Оплати»
     * writes. Absent — false: the buttons are drawn disabled with the reason,
     * never hidden, so a caller that forgot it shows the lock, not a gap.
     */
    canManageRates?: boolean;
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
    /**
     * The merge right: the card's two actions of «ДЛ-1c» S3, the merge and
     * the removal of an empty card, beside «Архівувати».
     */
    canMerge?: boolean;
    /** After a merge started here: the card that stayed, whose journal has the line. */
    onMerged?: (keptId: number) => void;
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
    /** The day `liveAttendance` was read for, while a chosen day loads («Р-27m»). */
    attendanceDay?: string | undefined;
    attDate: string;
    loadData: () => void;
    /** The person is finished with — archived, deleted, or simply closed. */
    onClosed: () => void;
    /**
     * Field tags from «До заповнення» (`INCOMPLETE_FIELD_LABELS`), ringed so
     * the person who clicked a row does not have to re-read it. A hint, never
     * a rule: nothing is validated differently because a tag arrived.
     */
    highlightFields?: readonly string[] | undefined;
    /**
     * The card the drawer draws (`PersonProfile`), at the head of «Дані» —
     * absent for a viewer the server reads no cards for.
     */
    profile?: ReactNode;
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
 * One person, whole: the person page's body («Р-27d» 3d-1, R4).
 *
 * The page `/panel/people/<id>` draws this under its back link: the person's
 * name and paperwork, then ONE tab row in place of the section's:
 * «Дані · Явка · Виробіток · Сканування · Оплати · Права · Журнал». It is what was the
 * card of «Люди» (`PersonCard`), and it took in the two others: the dossier
 * dialog of «Огляд» (`WorkerDossierModal`, the same hook and the same blocks,
 * fewer tabs) and HR's «Картка працівника» (`WorkerCardModal`), whose three
 * fields of its own — «Прізвище та ім’я», «Працює з», «Дата виходу» — and the
 * ringed blanks of «До заповнення» are on «Дані» now. Every act keeps its
 * right and meets the same server refusal it met there.
 *
 * Before the fold:
 *
 * Everything about somebody used to be spread over three sections and a modal:
 * «Штат» registered them, «HR-календар» marked them, «Журнал» recorded what was
 * done to them, and their rights were behind a full-screen blur opened from a
 * roster in a fourth place. This is all of it in one card with five tabs.
 *
 * Every rule, query and mutation is `useWorkerDossier`'s. The parent gives this component a `key` of the worker id: switching people
 * must remount it, because the hook snapshots its subject on mount.
 */
export default function PersonPageBody({
    worker,
    canManageSystem,
    canReadJournal,
    canAssignRoles,
    canOverrideAttendance,
    canEditContacts,
    canSetTableSignIn,
    canSeePay,
    canManageRates = false,
    canViewProduction,
    canCorrectProduction = false,
    canArchive,
    canMerge = false,
    onMerged,
    viewerCode,
    viewerRole,
    viewerRank = null,
    stealthGuard = null,
    liveAttendance,
    attendanceDay,
    attDate,
    loadData,
    onClosed,
    highlightFields = [],
    profile,
}: PersonPageBodyProps) {
    const missing = (field: string) => highlightFields.includes(field);
    // «Р-27m»: the panel's day — today, or the one chosen in the bar.
    const panelDay = usePanelDay();
    const isToday = attDate === panelDay.today;
    // «ДЛ-1c» S3: the picker, then «Об’єднання карток»; and the empty card's dry run.
    const [picking, setPicking] = useState(false);
    const [mergeInto, setMergeInto] = useState<number | null>(null);
    const [removing, setRemoving] = useState(false);
    const d = useWorkerDossier({
        worker,
        canAssignRoles,
        canEditContacts,
        viewerCode,
        viewerRole,
        viewerRank,
        liveAttendance,
        ...(attendanceDay !== undefined && { attendanceDay }),
        attDate,
        canSeePay,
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
    // Ties the grey «Зберегти» to the line saying why it is grey.
    const saveIdleId = useId();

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
        // view_all_logs and one of the two journal rights since «Ж-14»
        // (18.12.2026): view_action_logs, the plant-wide journal's right
        // («Р-16»), or view_people_logs, the acts with people alone. The tab
        // is drawn by the same rule, so it never opens on a refusal.
        ...(canReadJournal ? [{ id: 'journal', label: 'Журнал' }] : []),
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
        // `min-w-0`: the page is a flex item, and its automatic minimum is
        // the widest thing inside it. That is the person's own tablist —
        // «Дані Явка Виробіток Оплати Права Журнал» is 509px of `shrink-0`
        // buttons, and although the strip scrolls, the width still counted
        // and dragged the page out to 567px on a 390px phone (the card of
        // «Люди», 16.10.2026). The strip scrolls; the page may be narrow.
        <div className="flex min-w-0 flex-col gap-4">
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
            {canMerge && picking && (
                <MergePickerModal
                    isOpen
                    workerId={worker.id}
                    workerName={worker.full_name}
                    onClose={() => setPicking(false)}
                    onPick={(keptId) => {
                        setPicking(false);
                        setMergeInto(keptId);
                    }}
                />
            )}
            {canMerge && mergeInto !== null && (
                <MergeWorkersModal
                    isOpen
                    removedId={worker.id}
                    keptId={mergeInto}
                    onClose={() => setMergeInto(null)}
                    onMerged={(keptId) => (onMerged ? onMerged(keptId) : onClosed())}
                />
            )}
            {canMerge && removing && (
                <RemoveEmptyDialog
                    isOpen
                    workerId={worker.id}
                    onClose={() => setRemoving(false)}
                    onRemoved={onClosed}
                    onMerge={() => setPicking(true)}
                    onArchive={canArchive ? d.handleArchiveWorker : undefined}
                />
            )}

            <header className="flex flex-wrap items-baseline justify-between gap-x-4 gap-y-1">
                {/* The page's one heading. A name is never cut: it wraps. */}
                <h1 className="m-0 min-w-0 text-2xl leading-tight font-bold tracking-tight break-words text-ink">
                    {d.worker.full_name}
                </h1>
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
                variant="line"
                scrollHint
                label="Про людину"
                tabs={tabs}
                active={activeTab}
                onChange={(id) => setTab(id as PersonTabId)}
            />

            <TabPanel id="data" active={activeTab}>
                {/* The drawer's card beside the form from 1024 px — what the
                    person is today next to what the office files — and on top
                    of it below. A viewer the server reads no cards for gets
                    the form alone. */}
                <div
                    className={`grid min-w-0 items-start gap-4 ${
                        profile ? 'lg:grid-cols-[minmax(0,440px)_minmax(0,1fr)]' : ''
                    }`}
                >
                    {profile && <Card padding="lg">{profile}</Card>}
                    <Card padding="md" className="flex min-w-0 flex-col gap-4">
                        {canEditContacts && (
                            <div
                                className={
                                    missing('photo')
                                        ? 'rounded-lg outline-2 outline-offset-4 outline-warning'
                                        : undefined
                                }
                            >
                                <DossierPhoto workerId={d.worker.id} {...d.photo} />
                            </div>
                        )}

                        {/* From HR's card: the line above holds the STORED name,
                        so a mistyped correction is visibly a correction and
                        not the person quietly becoming somebody else. */}
                        {canEditContacts && (
                            <Input
                                label="Прізвище, ім’я, по батькові"
                                inputSize="sm"
                                placeholder="Петренко Іван Петрович"
                                value={d.editData.full_name}
                                onChange={(e) => d.patchEdit({ full_name: e.target.value })}
                                error={d.nameError || undefined}
                                highlight={missing('full_name')}
                                hint="Щонайменше два слова - так це друкується в табелі. По батькові - якщо є"
                                autoComplete="off"
                            />
                        )}
                        {canEditContacts && d.rename.shown && (
                            <SimilarPeopleNotice
                                matches={d.rename.matches}
                                acknowledged={d.rename.acknowledged}
                                onAcknowledge={d.rename.onAcknowledge}
                                canRestore={canArchive}
                                actionWord="Зберегти"
                            />
                        )}

                        {/* Two fields side by side is 150px each on a phone,
                        and «Керівник зміни» does not fit in 150px. */}
                        <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
                            <Input
                                label="ID-код"
                                inputSize="sm"
                                className="font-semibold"
                                highlight={missing('unique_code')}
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
                        {/* «Ж-11» (P-233 D1): the kind and its date on one
                        row, the date named by the kind it dates:
                        «Офіційно з» is the official date the office asks for. */}
                        {d.employmentKnown && (
                            <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
                                <Select
                                    label="Оформлення"
                                    selectSize="sm"
                                    className="font-semibold"
                                    placeholder="Не вказано"
                                    options={EMPLOYMENT_OPTIONS}
                                    highlight={missing('employment_kind')}
                                    // «Ж-11b»: one's own «Оформлення» is another
                                    // manager's; the sentence stands below.
                                    disabled={d.employmentLocked !== null}
                                    value={d.editData.employment_kind ?? ''}
                                    onChange={(e) =>
                                        d.chooseEmployment(
                                            (e.target.value || null) as EmploymentKind | null,
                                        )
                                    }
                                    {...(d.employmentHint && { hint: d.employmentHint })}
                                />

                                {/* «Ж-9b»: the day the paper counts the kind
                                from - a list by «Оформлення» for a past day
                                reads it. */}
                                {d.editData.employment_kind && (
                                    <DateField
                                        label={EMPLOYMENT_SINCE_LABELS[d.editData.employment_kind]}
                                        inputSize="sm"
                                        min={d.kindSinceMin ?? undefined}
                                        max={d.kindSinceMax}
                                        highlight={missing('employment_kind_since')}
                                        disabled={d.employmentLocked !== null}
                                        value={d.kindSince}
                                        onChange={(iso) => d.setKindSince(iso ?? '')}
                                        hint={withFloorLine(
                                            d.kindSinceHint ??
                                                EMPLOYMENT_SINCE_HINTS[d.editData.employment_kind],
                                            d.kindSinceMin,
                                        )}
                                    />
                                )}
                            </div>
                        )}
                        {d.employmentLocked && (
                            <p className="m-0 text-xs text-ink-muted">{d.employmentLocked}</p>
                        )}

                        {/* P-154 B3: what the base holds, as saved, and the way
                        back from the last change. A text button with no
                        dialog — typing the change again restores it. */}
                        {d.employmentLine && (
                            <div className="flex flex-wrap items-baseline gap-x-3 gap-y-1 text-xs text-ink-muted">
                                <span>{d.employmentLine}</span>
                                {canEditContacts && d.canUndoEmployment && (
                                    <Button
                                        type="button"
                                        variant="ghost"
                                        size="sm"
                                        onClick={d.undoEmployment}
                                        disabled={
                                            d.isUndoingEmployment || d.employmentLocked !== null
                                        }
                                    >
                                        Скасувати останню зміну
                                    </Button>
                                )}
                            </div>
                        )}

                        {/* «Перший робочий день» («Ж-11» D2, was «Працює з»):
                        the first day already worked - no future; a first day
                        still to come is «Дата виходу» below. */}
                        {d.sinceKnown && (
                            <DateField
                                label="Перший робочий день"
                                inputSize="sm"
                                max={todayLocalISO()}
                                highlight={missing('employed_since')}
                                value={d.editData.employed_since ?? ''}
                                onChange={(iso) => d.patchEdit({ employed_since: iso ?? '' })}
                                hint="Заповнено з першої відмітки явки, якщо вона є"
                            />
                        )}

                        {/* Only for somebody who has not started yet: for anybody
                        else a date here would put them straight into the
                        archive until that day (owner, 27.08.2026). A start
                        entered by mistake stays cancellable while it is set. */}
                        {canEditContacts && !hasStarted(d.worker.starts_on, todayLocalISO()) && (
                            <DateField
                                label="Дата виходу"
                                inputSize="sm"
                                min={todayLocalISO()}
                                value={d.editData.starts_on ?? ''}
                                onChange={(iso) => d.patchEdit({ starts_on: iso ?? '' })}
                                hint="Людина в архіві до цього дня. Порожньо - вивести на роботу зараз"
                            />
                        )}

                        {canEditContacts && (
                            <DossierContacts {...d.contacts} highlightPhone={missing('phone')} />
                        )}
                        {(canSetTableSignIn ?? canEditContacts) && (
                            <DossierStationPin workerId={d.worker.id} />
                        )}
                        {(canSetTableSignIn ?? canEditContacts) && (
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
                        immediate mutations, and always were. Grey until the
                        form differs from what was loaded, as on HR's old card:
                        an untouched card has nothing to send. */}
                        <div className="flex flex-wrap items-center gap-3 border-t border-line pt-4">
                            <Button
                                variant="primary"
                                className="flex-[2]"
                                onClick={d.handleSaveWorker}
                                isLoading={d.isSaving}
                                disabled={d.isArchiving || (!d.isDirty && !d.isSaving)}
                                aria-describedby={
                                    !d.isDirty && !d.isSaving ? saveIdleId : undefined
                                }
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
                            {/* A row of their own: beside «Зберегти» the merge's
                                label broke onto two lines at every width. */}
                            {canMerge && !d.isFounder && (
                                <div className="flex w-full flex-wrap gap-3">
                                    <Button
                                        variant="outline"
                                        className="min-w-[240px] flex-1"
                                        disabled={d.isSaving}
                                        onClick={() => setPicking(true)}
                                    >
                                        <Merge size={16} aria-hidden="true" />
                                        Об’єднати з іншою карткою…
                                    </Button>
                                    <Button
                                        variant="outline"
                                        className="min-w-[240px] flex-1"
                                        disabled={d.isSaving}
                                        onClick={() => setRemoving(true)}
                                    >
                                        <Trash2 size={16} aria-hidden="true" />
                                        Видалити порожню картку
                                    </Button>
                                </div>
                            )}
                            {/* Why «Зберегти» is grey — said once, quietly, and
                                gone with the first change. */}
                            {!d.isDirty && !d.isSaving && (
                                <p
                                    id={saveIdleId}
                                    className="m-0 basis-full text-xs text-ink-muted"
                                >
                                    Змін немає
                                </p>
                            )}
                        </div>
                    </Card>
                </div>
            </TabPanel>

            <TabPanel id="attendance" active={activeTab}>
                <Card padding="md" className="min-w-0">
                    <DossierAttendance
                        record={d.activeAttRecord}
                        history={d.attHistory}
                        attDate={attDate}
                        isToday={isToday}
                        marksPending={d.marksPending}
                        historyByDay={d.historyByDay}
                        exported={d.exportedFacts}
                        onConfirmCorrection={d.confirmCorrection}
                        isCorrecting={d.isCorrecting}
                        corrected={d.correctedLine}
                        canOverride={canOverrideAttendance && !d.ownHoursLocked}
                        onRefresh={d.refreshMarks}
                        onReset={() => void d.handleResetAttendance()}
                        isResetting={d.isResetting}
                        draft={d.overrideData}
                        setDraft={d.setOverrideData}
                        onSeedDraft={d.seedOverride}
                        onSubmitOverride={d.handleOverrideSubmit}
                        onPickVariant={d.handlePickVariant}
                        isSubmitting={d.isOverriding}
                        door={<DossierDoorLine workerId={d.worker.id} day={attDate} />}
                    />
                </Card>
            </TabPanel>

            <TabPanel id="output" active={activeTab}>
                <Card padding="md" className="min-w-0">
                    <PersonOutput
                        workerId={d.worker.id}
                        attDate={attDate}
                        printedToday={d.worker.today_total}
                        isToday={isToday}
                    />
                </Card>
            </TabPanel>

            {canViewProduction && (
                <TabPanel id="scans" active={activeTab}>
                    <Card padding="md" className="min-w-0">
                        <PersonDayTimeline
                            workerId={d.worker.id}
                            attDate={attDate}
                            onDayChange={panelDay.setDay}
                            canCorrect={canCorrectProduction}
                        />
                    </Card>
                </TabPanel>
            )}

            {canSeePay && (
                <TabPanel id="pay" active={activeTab}>
                    {/* «Р-27y»: below 640 px the frame goes, so the calendar's
                        cells reach ≈ 45 px on a phone. */}
                    <Card
                        padding="md"
                        className="min-w-0 max-sm:border-0 max-sm:bg-transparent max-sm:p-0"
                    >
                        <WorkerPaymentsPanel
                            workerId={d.worker.id}
                            day={attDate}
                            canPay={canSeePay}
                            canOverride={canOverrideAttendance && !d.ownHoursLocked}
                            canManageRates={canManageRates}
                        />
                    </Card>
                </TabPanel>
            )}

            <TabPanel id="rights" active={activeTab}>
                <Card padding="md" className="min-w-0">
                    {canAssignRoles ? (
                        <DossierRights
                            workerId={d.worker.id}
                            isSelf={d.isSelf}
                            wearsPostBundle={d.wearsPostBundle}
                            onChangePassword={d.openPasswordForm}
                            canResetPassword={d.canResetPassword}
                            onResetPassword={() => void d.handleResetPassword()}
                            isResettingPassword={d.isResettingPassword}
                            // «СК-54»: the keeper of the hour, the reset's gate
                            // with `manage_system`, as on the server.
                            canReopenFirstPassword={canManageSystem && d.canResetPassword}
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
                </Card>
            </TabPanel>

            <TabPanel id="journal" active={activeTab}>
                <Card padding="md" className="min-w-0">
                    <PersonJournal workerId={d.worker.id} day={isToday ? null : attDate} />
                </Card>
            </TabPanel>
        </div>
    );
}
