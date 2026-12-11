import { createElement, useMemo, useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';

import ArchiveWorkerDialog from '@/features/staff/ArchiveWorkerDialog';
import PostChangeRightsDialog from '@/features/staff/PostChangeRightsDialog';
import type { ArchiveChoice } from '@/lib/workerStatus';
import {
    fetchRightsExceptions,
    rightsResetLine,
    type RightsException,
} from '@/features/staff/rightsExceptions';

import {
    adminApi,
    type EmploymentBlock,
    type PhotoCrop,
    type StaffMember,
    type WorkerContacts,
} from '@/api/admin.api';
import {
    dayExportedFrom,
    directorApi,
    type DayExported,
    type LiveAttendanceRow,
} from '@/api/director.api';
import { foremanApi } from '@/api/foreman.api';
import { ApiError } from '@/api/client';
import { postOptions, similarFromRefusal, staffApi, type SimilarPerson } from '@/api/staff.api';
import { useSimilarPeople } from '@/features/staff/useSimilarPeople';
import { directorKeys, foremanKeys, staffKeys } from '@/api/queryKeys';
import { useConfirm, useToast, type SelectOption } from '@/components/ui';
import { workerPhotoSourceUrl } from '@/api/workerPhotos.api';
import {
    emailError,
    firstError,
    fullNameError,
    normalizePhone,
    phoneError,
    uniqueCodeError,
} from '@/lib/validators';
import { usePanelDay } from '@/features/panel/panelDay';
import { formatFullDate } from '@/lib/date';
import {
    draftFromRecord,
    type OverrideDraft,
} from '@/features/control-panel/sections/dossier/attendance.utils';
import { todayLocalISO } from '@/lib/date';
import { shortenName } from '@/features/control-panel/sections/director.utils';
import {
    employmentAfterPost,
    employmentHistoryLine,
    isTraineePost,
    sinceShiftHint,
    traineePostHint,
    undoneLine,
    type EmploymentKind,
} from '@/lib/employment';
import {
    MANAGEMENT_SPECIALIZATIONS,
    SUPERVISOR_RANK,
    SYSTEM_ROLE_LABELS,
    SYSTEM_ROLE_RANK,
    getRoleLabel,
    isPostBundle,
    normalizeRoleKey,
} from '@/lib/roles';

/** The open «Змінити посаду?» question — see `PostChangeRightsDialog`. */
interface PostChangeQuestion {
    /** What «Застосувати права посади» would remove; null when not readable. */
    exceptions: RightsException[] | null;
}

export interface WorkerDossierParams {
    /** The subject as the roster currently has them — snapshotted on mount. */
    worker: StaffMember;
    /**
     * Whether the viewer holds `assign_roles` — may put a named bundle on this
     * person, and may therefore read the list of bundles to choose from.
     *
     * Split from `canGrantElite` on 27.08.2026. They were one flag because one
     * right, manage_system, used to answer both questions; the HR manager now
     * holds the second without the first, and conflating them would have given
     * her the audit log and the printer registry to get her a Select.
     */
    canAssignRoles: boolean;
    /**
     * Whether the viewer holds `register_workers` — the right the contacts
     * endpoint is itself gated on. Without it the block is not drawn: a control
     * that is absent before the click beats a 403 after it.
     */
    canEditContacts: boolean;
    /** The viewer's own payroll number — a dossier may be their own. */
    viewerCode: string | null;
    /** The viewer's own system role: it decides which roles may be handed out. */
    viewerRole: string;
    /**
     * The viewer's own rank, as the server answered it («Л-2d», fix 8).
     *
     * The ladder below used to be read out of `GET /admin/roles`, which does
     * not list post bundles — and a foreman, a senior and the group leader all
     * wear one. Their rank came back 0, so the dossier offered them nothing and
     * refused them everything, while the server had them at 3, 1 and 4. Null
     * from a caller that has no session answer to hand; the old lookup is still
     * the fallback.
     */
    viewerRank?: number | null;
    liveAttendance: LiveAttendanceRow[];
    /**
     * The day `liveAttendance` was read for («Р-27m»). It lags `attDate` while
     * a newly chosen day is being read; the marks reseed when it catches up.
     * Defaults to `attDate`.
     */
    attendanceDay?: string;
    /** The day the panel is showing — a reset and an override act on it. */
    attDate: string;
    /**
     * export_salary — whether a `day_exported` refusal may show the day's pay
     * before and after. The server sends the pair to every holder of
     * `correct_exported_day`, which does not imply this right («Р-27m»).
     */
    canSeePay?: boolean;
    loadData: () => void;
    /** What "the dossier is finished with this person" means to the caller. */
    onClose: () => void;
    /**
     * Whether a successful «Зберегти» also means «finished with this person».
     *
     * True for the dialog: a modal that stays open over a save that worked is
     * a modal somebody has to dismiss twice. False for «Люди», where the card
     * IS the page — closing it there deselects the person and throws the
     * reader back to «Оберіть людину», which is what the owner reported as
     * «карточка пропадає после сохранения» (27.08.2026). The other exits —
     * archiving, deleting, a role change that revokes the session — close in
     * both, because after those the person on screen is no longer the person
     * in the list.
     */
    closeOnSave?: boolean;
}

/**
 * The write a `day_exported` refusal answered, to resend with the reason
 * («Р-27m»). It carries its own day: the resend goes to the day the server
 * refused, never to whatever day the panel has moved to since.
 */
type RefusedWrite =
    { act: 'override'; day: string; draft: OverrideDraft } | { act: 'reset'; day: string };

/** The refusal's facts without the money pair, for a viewer without export_salary. */
function withoutPay(facts: DayExported): DayExported {
    const kept = { ...facts };
    delete kept.pay_before;
    delete kept.pay_after;
    return kept;
}

/** What one «Зберегти» sent: the form as it stood, and the values it normalised. */
interface SavedForm {
    edit: StaffMember;
    /** The cleaned name, or null when the name was not part of the save. */
    name: string | null;
    phone: string | null;
    email: string | null;
    /** «Діє з» as the card holds it after this save («Ж-9b»). */
    kindSince: string | null;
}

/**
 * The subject snapshot after a save the server accepted: the loaded copy with
 * every field «Дані» saves replaced by what was sent, so the form compares
 * equal to it again. Fields the save leaves alone keep their loaded value; the
 * two office columns move only where the server shipped them, and the stealth
 * reason and deadline fall to null once nothing hides the person — the server
 * clears them itself then.
 */
function baselineAfterSave(
    prev: StaffMember,
    sent: SavedForm,
    employmentKnown: boolean,
    sinceKnown: boolean,
): StaffMember {
    const e = sent.edit;
    const stealthed = Boolean(e.is_hidden || e.is_hidden_from_status);
    return {
        ...prev,
        ...(sent.name !== null && { full_name: sent.name }),
        unique_code: e.unique_code,
        specialization: e.specialization || '',
        starts_on: e.starts_on || null,
        ...(sinceKnown && { employed_since: e.employed_since || null }),
        ...(employmentKnown && {
            employment_kind: e.employment_kind ?? null,
            employment_kind_since: sent.kindSince,
        }),
        is_hidden: e.is_hidden,
        is_hidden_from_status: Boolean(e.is_hidden_from_status),
        show_in_status_when_hidden: Boolean(e.show_in_status_when_hidden),
        can_mark_self: Boolean(e.can_mark_self),
        stealth_reason: stealthed ? (e.stealth_reason ?? '') : null,
        stealth_until: stealthed ? (e.stealth_until ?? null) : null,
    };
}

/**
 * Everything the dossier knows about one person, minus how it is drawn.
 *
 * A modal and a section of a page are two frames around the same subject, and
 * the rules inside — which bundles this viewer may hand out, what a save
 * actually sends, whether the person is their own dossier — must not be
 * decided twice. They are decided here, once, and both frames render the
 * answers. The `dossier/` components take those answers as props for the same
 * reason: a presentational file cannot grow a second opinion.
 *
 * Two things are snapshots on purpose and stay that way. `useDirectorData`
 * refetches every 120 s (invariant 24) and on every notify_dashboard push —
 * that is, on every mark any foreman in the shop makes — so a live subject
 * re-rendered the whole dossier under the reader's hands, and live marks
 * overwrote a half-typed correction mid-edit. «Оновити» is the way to fresh
 * data.
 */
export function useWorkerDossier({
    worker: liveWorker,
    canAssignRoles,
    canEditContacts,
    viewerCode,
    viewerRole,
    viewerRank: serverViewerRank = null,
    liveAttendance,
    attendanceDay,
    attDate,
    canSeePay = false,
    loadData,
    onClose,
    closeOnSave = true,
}: WorkerDossierParams) {
    const toast = useToast();
    const confirm = useConfirm();
    const queryClient = useQueryClient();
    // Whether the «Змінити пароль» form is up. It asks for the person's current
    // password, so it is a thing the two of them do together at one screen —
    // not a step the dossier can complete on its own.
    const [passwordFormOpen, setPasswordFormOpen] = useState(false);
    // A SNAPSHOT of the subject, for the same reason the marks below are one.
    // MainTab derives this prop from useDirectorData, which refetches every
    // 120 s (invariant 24) AND on every notify_dashboard("attendance") — that
    // is, on every mark any foreman in the shop makes. Each push handed this
    // modal a newly built object, and a thousand-line dossier re-rendered
    // whole, over a full-screen blur. «Оновити» pulls the current copy.
    const [worker, setWorker] = useState(liveWorker);
    const [editData, setEditData] = useState<StaffMember>({
        ...worker,
        specialization: normalizeRoleKey(worker.specialization),
    });
    const [modalError, setModalError] = useState<string | null>(null);
    // «К-N6»: the open «Змінити посаду?» question and the exceptions it names;
    // null while nothing is being asked.
    const [postChange, setPostChange] = useState<PostChangeQuestion | null>(null);

    // The assignable posts come from the server dictionary (owner decision
    // D-5), not the static list: the director adds and retires posts at
    // runtime, and the static list also carried management roles — which the
    // backend now refuses, so offering them here would only produce errors.
    // The payload also carries this reader's own rank; see `specOptions`.
    const { data: directory } = useQuery({
        queryKey: staffKeys.specializations(),
        queryFn: staffApi.getSpecializations,
        staleTime: 1000 * 60 * 60,
    });

    // The bundles as they are RIGHT NOW, not the map compiled into this build.
    // Since D1 they are machinery, not a menu: the list is read only to name
    // the bundle in the header and to place the viewer on the rank ladder.
    // Post bundles are filtered out of it server-side — the post's own name
    // does their naming.
    const { data: rolesPayload } = useQuery({
        queryKey: staffKeys.systemRoles(),
        queryFn: () => staffApi.getSystemRoles(),
        enabled: canAssignRoles,
        staleTime: 1000 * 60,
    });
    // `null` means «ще не чіпали», so the field shows whatever the query last
    // answered. Seeding these from an effect instead would be a setState inside
    // an effect — a cascading render, and a half-typed number thrown away the
    // moment a refetch landed.
    const [phoneDraft, setPhoneDraft] = useState<string | null>(null);
    const [emailDraft, setEmailDraft] = useState<string | null>(null);

    // Read per dossier rather than off the roster, and not cached at all:
    // /admin/leaderboard is refetched every two minutes on every management
    // screen and the server keeps personal contacts out of it on purpose.
    const { data: contacts, isLoading: contactsLoading } = useQuery({
        queryKey: staffKeys.workerContacts(worker.id),
        queryFn: () => adminApi.getWorkerContacts(worker.id),
        enabled: canEditContacts,
        staleTime: 0,
        gcTime: 0,
    });

    // Held here rather than read back off the roster, for the same reason the
    // subject itself is a snapshot: `loadData()` decides when the roster comes
    // round again, and a face that appears two minutes after it was uploaded
    // reads as an upload that did not work.
    const [photoVersion, setPhotoVersion] = useState<number | null>(worker.photo_version ?? null);
    /**
     * The window the current photograph was cut at, once this session knows it.
     *
     * Undefined for a photograph that was already on the card when the dossier
     * opened: the roster carries the version and nothing else about the
     * picture, and the editor asks the source-frame route for the window it
     * does not have. Set here only so an upload and the crop that follows it
     * do not need a round trip in between.
     */
    const [photoCrop, setPhotoCrop] = useState<PhotoCrop | undefined>(undefined);
    /** Set by an upload, cleared by «Так» — see AvatarPicker's `crop` prop. */
    const [cropUnchecked, setCropUnchecked] = useState(false);

    const storedPhone = contacts?.phone ?? null;
    const storedEmail = contacts?.email ?? null;
    const phone = phoneDraft ?? storedPhone ?? '';
    const email = emailDraft ?? storedEmail ?? '';
    // Normalised on the way out and not while typing: rewriting the box under
    // somebody's cursor as they enter «066…» is a form fighting the person
    // filling it in. Empty stays null — «no phone» is an ordinary answer.
    const nextPhone = normalizePhone(phone) || null;
    const nextEmail = email.trim().toLowerCase() || null;
    // What is wrong with what is on screen right now, from `lib/validators.ts`
    // — the same rules the registration form and the server apply.
    const contactProblem = firstError(phoneError(phone), emailError(email));
    const identityProblem = uniqueCodeError(editData.unique_code ?? '');

    // «Прізвище та ім’я», «Працює з» and «Дата виходу» — the three fields the
    // HR card («Картка працівника») carried alone until it folded into the
    // person page («Р-27d» 3d-1). Same contract: an emptied name is not
    // «стерти ім'я» (there is no such state), so it means unchanged, and only
    // a name actually being changed is checked — a save that fills in a phone
    // must not be blocked by a name entered as one word three years ago.
    const nextName = (editData.full_name ?? '').trim().replace(/\s+/g, ' ');
    const nameChanged = nextName !== '' && nextName !== worker.full_name;
    const nameProblem = nameChanged ? fullNameError(nextName) : null;

    // «ДЛ-1a» (P-159 D4): a rename is asked the question registration is —
    // completing a short name into a full one is exactly how a second card
    // meets the first. The live read while the new name is typed, a 409's own
    // `matches` if one arrives anyway, and the tick «Це інша людина»; the
    // refusal and the tick each belong to the name they were given for, so
    // typing on drops both without an effect.
    const renameRead = useSimilarPeople(nextName, {
        excludeId: worker.id,
        enabled: canEditContacts && nameChanged,
    });
    const [renameRefusal, setRenameRefusal] = useState<{
        name: string;
        matches: SimilarPerson[];
    } | null>(null);
    const [renameAckFor, setRenameAckFor] = useState<string | null>(null);
    const refusedHere = renameRefusal?.name === nextName ? renameRefusal.matches : null;
    const renameShown = nameChanged && (refusedHere !== null || renameRead?.any === true);
    const renameAcknowledged = renameShown && renameAckFor === nextName;
    const nextStart = editData.starts_on || null;
    const startChanged = nextStart !== (worker.starts_on ?? null);
    /**
     * Whether the server shipped «Працює з» at all: it leaves with
     * «Оформлення» on EXPORT_SALARY, so `undefined` is «not yours to see».
     */
    const sinceKnown = worker.employed_since !== undefined;
    const nextSince = editData.employed_since || null;
    const sinceChanged = sinceKnown && nextSince !== (worker.employed_since ?? null);

    /**
     * Whether the server shipped «Оформлення» for this person at all.
     *
     * The column rides on EXPORT_SALARY — a foreman's copy of the roster
     * carries no such key — so `undefined` means «not yours to see» and `null`
     * means «nobody has said yet». Only the second is a field worth drawing,
     * which is why this is an absence test and not a truthiness one. The same
     * decision `sinceKnown` makes from `employed_since`: the two office
     * columns leave the server together or not at all.
     */
    const employmentKnown = worker.employment_kind !== undefined;
    const nextEmployment = editData.employment_kind ?? null;

    /**
     * «Діє з» («Ж-9b», P-138 D6): the day the paper counts the kind from.
     *
     * `null` is untouched — a changed kind then counts from today, the
     * server's default, and the field shows today. A date typed for an
     * unchanged kind is a correction of the date alone, earlier or later
     * (P-154 B2, act 2); the server re-files the rows and journals the old and
     * the new date. Never later than today (a hire entered ahead: their first
     * day), and the server refuses a date that reaches the run before in its
     * own words.
     */
    const [kindSinceInput, setKindSinceInput] = useState<string | null>(null);
    const kindChanged = employmentKnown && nextEmployment !== (worker.employment_kind ?? null);
    const storedKindSince = worker.employment_kind_since ?? null;
    const kindSince = kindSinceInput ?? (kindChanged ? todayLocalISO() : (storedKindSince ?? ''));
    const kindSinceMax =
        worker.starts_on && worker.starts_on > todayLocalISO() ? worker.starts_on : todayLocalISO();
    const kindSinceChanged =
        employmentKnown &&
        nextEmployment !== null &&
        Boolean(kindSinceInput) &&
        (kindChanged || kindSinceInput !== storedKindSince);
    /**
     * What the base holds, as saved (P-154 B3): the quiet line under the two
     * fields, the hint while a typed date differs from the saved one and the
     * kind is untouched, and whether «Скасувати останню зміну» has anything to
     * go back to. All null where the column never arrived.
     */
    const employmentPrevious = worker.employment_previous ?? null;
    const employmentLine = employmentKnown
        ? employmentHistoryLine(worker.employment_kind ?? null, storedKindSince, employmentPrevious)
        : null;
    const kindSinceHint =
        employmentKnown && !kindChanged ? sinceShiftHint(storedKindSince, kindSinceInput) : null;
    // Only who may save the field may take it back: `canEditContacts` is the
    // card's save door (REGISTER_WORKERS), the column itself is EXPORT_SALARY's.
    const canUndoEmployment = canEditContacts && employmentKnown && employmentPrevious !== null;

    // Whether «Оформлення» holds the trainee-post suggestion rather than an
    // answer somebody picked — see `employmentAfterPost` (owner, 11.09.2026).
    const [employmentSuggested, setEmploymentSuggested] = useState(false);
    const employmentHint = employmentKnown
        ? traineePostHint(
              isTraineePost(directory?.posts, editData.specialization),
              nextEmployment,
              employmentSuggested,
          )
        : null;

    /**
     * A post picked in either frame, with the shared suggestion applied.
     *
     * On the pick and never on open, like the worker card: a dossier opened on
     * a trainee filed as nothing must not start life with an unsaved change.
     * Skipped where the column never arrived — a field nobody was sent must
     * not be a field that sends something.
     */
    const choosePost = (post: string) => {
        if (!employmentKnown) {
            setEditData((prev) => ({ ...prev, specialization: post }));
            return;
        }
        const next = employmentAfterPost(
            isTraineePost(directory?.posts, post),
            nextEmployment,
            employmentSuggested,
        );
        setEditData((prev) => ({ ...prev, specialization: post, employment_kind: next.kind }));
        setEmploymentSuggested(next.suggested);
    };

    /** «Оформлення» answered by hand — from here on it is nobody's suggestion. */
    const chooseEmployment = (kind: EmploymentKind | null) => {
        setEditData((prev) => ({ ...prev, employment_kind: kind }));
        setEmploymentSuggested(false);
    };

    // Whether the post this person holds is a code the dictionary refuses —
    // one spelled like a «набір прав» — rather than a trade. «Директор» was
    // the owner's example («що означає тут директор») and is no longer one of
    // these: since «Ж-1b» it is an ordinary dictionary row, and what is left on
    // the list are the three codes that are bundle codes as well.
    const currentIsManagement = MANAGEMENT_SPECIALIZATIONS.includes(editData.specialization);
    // Read from the FORM, not from the saved worker: the reason and the
    // deadline have to appear the moment a level is picked, before any save.
    const isStealthed = Boolean(editData.is_hidden || editData.is_hidden_from_status);

    /**
     * Which posts this viewer may actually put on somebody.
     *
     * A post hands out a bundle of its own, so offering one IS offering that
     * bundle, and the server puts it through the same ladder every role change
     * goes through (`services/admin_authority.role_grant_refusal`). Until «Ж-1b»
     * that made no difference on this screen — every dictionary post cloned
     * «Працівник» — but «Директор» and «Керівник зміни» are dictionary rows
     * now, standing on rank 6 and rank 5, so a foreman's dropdown carries two
     * posts he can only learn about by filling the form in and being refused.
     *
     * The rule itself is `postOptions`, shared with the three other «Посада»
     * dropdowns in the plant so that four screens cannot hold four opinions
     * about one ladder. Both ranks it needs ride in the dictionary payload,
     * this reader's own included, and either being unknown means «say nothing».
     *
     * The reader's rank is deliberately NOT derived from `viewerRole` here:
     * that would go through the map compiled into this build, which knows no
     * `post_17`, so a director appointed BY POST would come out rank 0 and
     * every post in the list would grey out — on the one screen that exists to
     * hand posts out. And deliberately not read off GET /admin/roles either,
     * which is where this started: that query is `enabled: canAssignRoles`, so
     * for the two readers the greying was written for it never runs at all —
     * the new «Керівник зміни», and a foreman handed the panel by name.
     */
    const specOptions = useMemo(() => {
        const options: SelectOption[] = [
            { value: '', label: 'Без посади' },
            ...postOptions(directory, 'assign'),
        ];
        // A worker may hold a post the dictionary does not offer. It stays in
        // the list so the field shows what he actually holds and a rates-only
        // save round-trips it unchanged — the backend allows keeping the
        // current value and refuses only a NEW assignment, which is why the
        // option is disabled rather than absent.
        const current = editData.specialization;
        if (current && !options.some((o) => o.value === current)) {
            // Two unrelated things used to share the label «(не активна)»: a
            // post retired from the dictionary, and a management code that was
            // never in it and never can be. The first is a decision the
            // director made; the second is how the system is built.
            const why = MANAGEMENT_SPECIALIZATIONS.includes(current)
                ? 'керівна посада'
                : 'виведена з ужитку';
            options.push({
                value: current,
                label: `${getRoleLabel(current)} (${why})`,
                disabled: true,
            });
        }
        return options;
    }, [directory, editData.specialization]);

    // A SNAPSHOT, not a live view: the dashboard pushes a fresh liveAttendance
    // array every few seconds, and this modal used to reseed the correction
    // form from every push — the director's half-typed hours were overwritten
    // mid-edit, and the whole dossier subtree re-rendered each time. The marks
    // are captured once when the dossier opens; «Оновити» pulls the current
    // ones on demand. By id, not full_name — two workers sharing a name are
    // two people, and the dossier used to show one's marks under the other.
    const [activeAttRecord, setActiveAttRecord] = useState<LiveAttendanceRow | undefined>(() =>
        liveAttendance.find((la) => la.worker_id === worker.id),
    );
    // Lazy initializer, so the form is already filled on the very first render
    // — the effect this replaced left it empty until after the first paint.
    const [overrideData, setOverrideData] = useState<OverrideDraft | null>(() =>
        draftFromRecord(activeAttRecord),
    );
    // «Х-9» on the card («Р-27m», D6): the last write refused because its day
    // is already on Drive, with the facts `ExportedDayConfirm` renders, and
    // the server's sentence after a confirmed correction — a state, not a toast.
    const [exported, setExported] = useState<{
        facts: DayExported;
        refused: RefusedWrite;
    } | null>(null);
    const [corrected, setCorrected] = useState<string | null>(null);

    // «Р-27m»: the snapshot belongs to a day. When the panel's day changes and
    // its read lands, the marks and the form reseed from it; after a write,
    // they reseed from the next read, so the new mark is what the list shows.
    const marksDay = attendanceDay ?? attDate;
    const [marksOf, setMarksOf] = useState({ day: marksDay, source: liveAttendance });
    const [reseedAfterWrite, setReseedAfterWrite] = useState(false);
    const newDay = marksDay !== marksOf.day;
    if (newDay || (reseedAfterWrite && liveAttendance !== marksOf.source)) {
        const next = liveAttendance.find((la) => la.worker_id === worker.id);
        setMarksOf({ day: marksDay, source: liveAttendance });
        setReseedAfterWrite(false);
        setActiveAttRecord(next);
        setOverrideData(draftFromRecord(next));
    }
    // A refusal and a correction's sentence are about one day: a move of the
    // panel's day ends them at once, before that day's read lands (review
    // 17.11: a 16.11 block left on 15.11 would have written 16.11's values
    // onto 15.11).
    const [stateDay, setStateDay] = useState(attDate);
    if (stateDay !== attDate) {
        setStateDay(attDate);
        setExported(null);
        setCorrected(null);
    }
    // The marks on screen are another day's while the chosen day is read.
    const marksPending = marksOf.day !== attDate;
    // A changed form makes a refusal's consequences stale: they were the
    // server's answer about the previous values.
    const editOverride = (draft: OverrideDraft) => {
        setOverrideData(draft);
        setExported(null);
        setCorrected(null);
    };

    // Closes over the latest liveAttendance prop, so a click reads whatever
    // the dashboard has pushed most recently. Reseeding the correction form
    // here is deliberate: the director asked for fresh data, edits included.
    const refreshMarks = () => {
        const next = liveAttendance.find((la) => la.worker_id === worker.id);
        setActiveAttRecord(next);
        setOverrideData(draftFromRecord(next));
        // The subject too: «Оновити» means "show me what the server has now",
        // and the dossier header carries the same live fields the roster does.
        setWorker(liveWorker);
        // A suggestion stands only over a filing nobody has made. If the server
        // now holds one, that answer wins — a filled field is never overwritten
        // — and the suggestion ends, because withdrawing it onto a filed
        // snapshot would send null. While the server still says nothing it is
        // left alone, so an ordinary post can take it back (review, 11.09.2026).
        const filed = liveWorker.employment_kind ?? null;
        if (employmentSuggested && filed !== null) {
            setEditData((prev) => ({ ...prev, employment_kind: filed }));
            setEmploymentSuggested(false);
        }
    };

    // The day travels in the variables: a toast or a resend names the day the
    // write was for, not the panel's day when the answer came back.
    const resetMutation = useMutation({
        mutationFn: ({ day, reason }: { day: string; reason?: string }) =>
            directorApi.resetWorkerAttendance(
                worker.id,
                day,
                reason !== undefined ? { confirm_correction: true, reason } : undefined,
            ),
        onSuccess: (res, { day, reason }) => {
            setExported(null);
            if (reason !== undefined) setCorrected(res.message);
            else toast.success(res.message || `Явку за ${formatFullDate(day)} скинуто`);
            // The snapshot must not keep showing marks the server just
            // deleted — the outcome of a reset is known: an empty day.
            setActiveAttRecord(undefined);
            setOverrideData(null);
            setReseedAfterWrite(true);
            void queryClient.invalidateQueries({ queryKey: directorKeys.all });
            loadData();
        },
        // «Х-9»: a shipped day answers with its consequences, drawn in
        // «Явка»; anything else is the server's sentence (invariant 29).
        onError: (error: Error, { day }) => {
            const facts = dayExportedFrom(error);
            if (facts) {
                setExported({
                    facts: canSeePay ? facts : withoutPay(facts),
                    refused: { act: 'reset', day },
                });
                return;
            }
            toast.error(error.message, 6000);
        },
    });

    const handleResetAttendance = async () => {
        const target = attDate;
        const day = formatFullDate(target);
        const ok = await confirm({
            title: `Скинути явку за ${day}?`,
            message:
                `${worker.full_name}: усі відмітки за ${day} буде видалено у всіх бригадирів. ` +
                'Працівник стане невідміченим, доки бригадир не відмітить його заново — ' +
                'авто-явка не повернеться сама.',
            confirmLabel: 'Скинути явку',
            danger: true,
        });
        if (!ok) return;
        setExported(null);
        setCorrected(null);
        resetMutation.mutate({ day: target });
    };

    // The ladder comes from the server, and falls back to the map shipped in
    // this build — the same fallback core/role_registry.py keeps, for the same
    // reason: an unreadable list of bundles must not break every dossier.
    const serverRoles = rolesPayload?.data ?? [];
    const roleLabelOf = (code: string) =>
        serverRoles.find((r) => r.role === code)?.label ?? SYSTEM_ROLE_LABELS[code] ?? code;
    const roleRankOf = (code: string) =>
        serverRoles.find((r) => r.role === code)?.rank ?? SYSTEM_ROLE_RANK[code] ?? 0;

    // Whoever is reading. The server's answer first — it is the only one that
    // knows a post bundle's rank, since `GET /admin/roles` leaves post bundles
    // out and the shipped table has a row for the seven builtins only. The
    // lookup stays as the fallback for a caller that has no session in hand.
    const viewerRank = serverViewerRank ?? roleRankOf(viewerRole);

    // Pay is a director's business and nobody else's. The endpoint behind this
    // form writes rates only for full authority, and /admin/leaderboard now
    // sends them only to full authority — so below that line the block would
    // draw four empty inputs that save nothing. Better it is not there.

    // A NAMED bundle beside the post in the header — «Директор», «Бригадир».
    // Null for a post-bundle wearer: their bundle is named after the post the
    // header already shows, and post bundles are filtered out of GET
    // /admin/roles anyway, so the raw `post_17` code must never leak out.
    const wearsNamedBundle =
        serverRoles.some((r) => r.role === worker.system_role) ||
        worker.system_role in SYSTEM_ROLE_LABELS;
    const roleBadge = wearsNamedBundle ? roleLabelOf(worker.system_role) : null;

    // The one account nothing can remove, mirroring remove_worker's last guard.
    // It used to read `system_role === 'super_admin'`, which locked the delete
    // button on EVERY «Директор» — the backend never went that far.
    const isFounder = worker.system_role === 'super_admin' && worker.id === 1;
    // Your own dossier. The server allows exactly one move on it — sideways
    // within your own rank — so the Select must offer exactly that and nothing
    // else. It used to offer the whole ladder and let the server say no, which
    // is how a swap between two equals at the top read as a flat refusal (owner
    // report, 19.08.2026, back when «Директор» was a second bundle of its own
    // beside «Керівник» rather than that bundle's name).
    const isSelf = viewerCode !== null && worker.unique_code === viewerCode;
    // «M2-21a»: the same answer the server's `refuse_own_hours` gives, read from
    // the card's `marks_own_hours`, so the override and the reset are not drawn.
    const ownHoursLocked = isSelf && worker.marks_own_hours === false;

    // Two different acts, and the difference is whether the current password is
    // on the table. A change is consented to — the person typed their own
    // password into the same form — so their session survives it. A reset is
    // taken without them, which is why the server keeps it to «Директор» and
    // «Програміст» and kills every session they hold.
    const changePasswordMutation = useMutation({
        mutationFn: (vars: { current: string; next: string }) =>
            adminApi.changeWorkerPassword(worker.id, vars.current, vars.next),
        onSuccess: () => {
            setPasswordFormOpen(false);
            toast.success(`Пароль змінено: ${shortenName(worker.full_name)}`);
        },
        onError: (error: Error) => toast.error(error.message, 6000),
    });

    const resetPasswordMutation = useMutation({
        mutationFn: () => adminApi.resetWorkerPassword(worker.id),
        onSuccess: () => {
            // «СК-48b»: the road to the new password depends on where the person
            // is, and the card below says which — so «Права» must be read again,
            // or it goes on drawing the password that is gone.
            void queryClient.invalidateQueries({ queryKey: staffKeys.workerRights(worker.id) });
            // A short name ends in an initial's full stop («Шпак Ж.»), which
            // closes the sentence too — never «Ж..».
            const who = shortenName(worker.full_name).replace(/\.$/, '');
            toast.success(`Пароль скинуто: ${who}. Що далі — нижче на картці.`, 9000);
        },
        onError: (error: Error) => toast.error(error.message, 6000),
    });

    /**
     * The door beside the wall: another hour for somebody who missed theirs.
     *
     * No confirmation, and that is the point rather than an omission. What it
     * does is open an hour on an account that has no password to lose, and it
     * undoes itself when the hour runs out — a dialog in front of it would put
     * the same weight on it as on the reset above, which ends every session
     * the person holds. The two buttons sit next to each other and must not
     * read alike.
     */
    const [revealedCode, setRevealedCode] = useState<{ workerId: number; code: string } | null>(
        null,
    );
    const reopenFirstPasswordMutation = useMutation({
        mutationFn: () => adminApi.reopenFirstPassword(worker.id),
        onSuccess: (answer) => {
            // «Права» draws the button off `first_password_open_until`, so the
            // stamp the server just wrote has to reach the tab — otherwise the
            // screen goes on offering an hour that is already running.
            void queryClient.invalidateQueries({ queryKey: staffKeys.workerRights(worker.id) });
            // The partner's one-time code («СК-32»). Held here rather than in a
            // toast, which is gone before anybody has finished reading it out.
            setRevealedCode(
                answer.data.code ? { workerId: worker.id, code: answer.data.code } : null,
            );
            // «Х-4b»: on a plant account the same button opens the login without
            // a password for fifteen minutes (the response key is still
            // `tablet`, a contract), and the toast must name that, not the hour.
            toast.success(
                answer.data.tablet === true
                    ? `${shortenName(worker.full_name)} може увійти без пароля протягом 15 хвилин: ` +
                          'сканує QR-код з екрана будь-якого столу, вводить свій номер і придумує пароль.'
                    : `${shortenName(worker.full_name)} має годину: прочитайте людині код, вона ` +
                          'зайде на сайт за своїм номером телефону, введе його й придумає пароль.',
                9000,
            );
        },
        onError: (error: Error) => toast.error(error.message, 6000),
    });

    /**
     * The lost phone («СК-32»). Asked first: the account has no second factor
     * until somebody binds a new chat, and only that person can.
     */
    const clearTelegramMutation = useMutation({
        mutationFn: () => adminApi.clearTelegram(worker.id),
        onSuccess: () => {
            void queryClient.invalidateQueries({ queryKey: staffKeys.workerRights(worker.id) });
            toast.success(`Прив'язку Telegram очищено: ${shortenName(worker.full_name)}.`);
        },
        onError: (error: Error) => toast.error(error.message, 6000),
    });

    const handleClearTelegram = async () => {
        const ok = await confirm({
            title: "Очистити прив'язку Telegram?",
            message:
                `${worker.full_name} не отримуватиме повідомлень і не підтверджуватиме вхід, поки ` +
                'не підключить Telegram знову. Попередній чат отримає про це повідомлення.',
            confirmLabel: "Очистити прив'язку",
            danger: true,
        });
        if (!ok) return;
        clearTelegramMutation.mutate();
    };

    const handleResetPassword = async () => {
        // «СК-48b» (owner, 09.12.2026): on a plant account the next login does
        // not simply ask for a new password — inside the hall it takes a
        // table's code, and outside it the keeper's code over the phone. The
        // partner's sentence stays the partner's.
        const nextStep =
            worker.is_external === true
                ? 'Під час наступного входу за своїм номером людина побачить прохання придумати новий ' +
                  'пароль, а після нього підключить Telegram знову. '
                : 'Новий пароль людина придумає сама: у цеху - з коду на екрані столу; не на заводі - ' +
                  'за кодом, який ви продиктуєте телефоном («Вхід без QR-коду»). ';
        const ok = await confirm({
            title: 'Скинути пароль?',
            message:
                `${worker.full_name} втратить пароль негайно, разом з усіма активними сесіями. ` +
                nextStep +
                'Робіть це лише тоді, коли пароль забуто або скомпрометовано.',
            confirmLabel: 'Скинути й завершити сесії',
            danger: true,
        });
        if (!ok) return;
        resetPasswordMutation.mutate();
    };

    // Save, delete and override are mutations rather than hand-rolled async
    // handlers for one reason: the buttons had no in-flight state, so a second
    // tap on a slow network sent the request again — and the override's
    // `finally { setIsOverriding(false) }` ran after `onClose()` had already
    // unmounted the modal.
    const saveMutation = useMutation({
        // `keepOverrides` is the answer to «Змінити посаду?» («К-N6») and is
        // false on every save that leaves the post alone.
        mutationFn: async (keepOverrides: boolean) => {
            // What this save sends, carried to onSuccess so the baseline moves
            // to exactly these values and not to whatever was typed while the
            // request was in flight.
            const sent: SavedForm = {
                edit: editData,
                name: nameChanged ? nextName : null,
                phone: nextPhone,
                email: nextEmail,
                kindSince:
                    nextEmployment === null
                        ? null
                        : kindSinceChanged
                          ? kindSinceInput
                          : kindChanged
                            ? todayLocalISO()
                            : storedKindSince,
            };
            const res = await adminApi.updateWorkerProfile(editData.id, {
                unique_code: editData.unique_code,
                specialization: editData.specialization || '',
                // The HR card's three, each only when it moved (absent = «не чіпати»).
                ...(nameChanged && { full_name: nextName }),
                // Only past the warning the card drew and the tick answered.
                ...(nameChanged && renameAcknowledged && { allow_duplicate_name: true }),
                ...(startChanged && { starts_on: nextStart }),
                ...(sinceChanged && { employed_since: nextSince }),
                // Sent only as true: an absent key is the default answer, the
                // wipe, and what every older client sends anyway.
                ...(keepOverrides && { keep_overrides: true }),
                // Only when actually changed: an omitted flag means "leave it
                // alone", and only super_admin/director may send one at all —
                // an elite foreman's rates-only save must not trip the 403.
                ...(editData.is_hidden !== worker.is_hidden && {
                    is_hidden: editData.is_hidden || false,
                }),
                ...(Boolean(editData.is_hidden_from_status) !==
                    Boolean(worker.is_hidden_from_status) && {
                    is_hidden_from_status: editData.is_hidden_from_status || false,
                }),
                ...(Boolean(editData.show_in_status_when_hidden) !==
                    Boolean(worker.show_in_status_when_hidden) && {
                    show_in_status_when_hidden: editData.show_in_status_when_hidden || false,
                }),
                ...(Boolean(editData.can_mark_self) !== Boolean(worker.can_mark_self) && {
                    can_mark_self: editData.can_mark_self || false,
                }),
                // Sent whenever the person is (or is becoming) hidden, changed
                // or not: the server needs the reason in the payload to accept
                // a stealth it did not already have one for. Once nothing hides
                // them, both are omitted — the server clears them itself.
                ...(isStealthed && {
                    stealth_reason: editData.stealth_reason ?? '',
                    stealth_until: editData.stealth_until ?? null,
                }),
                // «Оформлення», on the same contract as the contacts below: an
                // absent key is «не чіпати», and only a real change is sent.
                // Guarded by `employmentKnown` as well as by the comparison,
                // because the two say different things — a viewer the column
                // never reached has nothing to compare, and a save of theirs
                // must not carry an opinion about what HR filed.
                ...(employmentKnown &&
                    nextEmployment !== (worker.employment_kind ?? null) && {
                        employment_kind: nextEmployment,
                    }),
                // «Діє з» only when somebody typed it: untouched, the server
                // counts a change from today (or a future hire's first day).
                ...(kindSinceChanged &&
                    kindSinceInput && { employment_kind_since: kindSinceInput }),
                // The one pair here that must NOT be sent the way the rates
                // are. An absent key means «не чіпати» and null means «стерти»
                // — the server tells them apart by pydantic's model_fields_set
                // — so a rates-only save by a second director would wipe the
                // phone the HR manager entered that morning. The comparison is
                // against what the SERVER said, which also covers the save sent
                // before the GET has answered: the field is empty, the stored
                // value is unknown, the two agree, and nothing goes.
                ...(nextPhone !== storedPhone && { phone: nextPhone }),
                ...(nextEmail !== storedEmail && { email: nextEmail }),
            });
            return { res, sent };
        },
        onSuccess: ({ res, sent }) => {
            // The saved values are the new «what was loaded»: «Зберегти» greys
            // again, and the next save does not resend a name or a post that is
            // already stored. The header reads the same snapshot, so it shows
            // the saved name and post at once instead of after «Оновити».
            // «Ж-9» (P-154 B3): the office's block as the base now holds it, so
            // the line and the cancel button speak of this save, not the last load.
            const held = res.data?.employment;
            setWorker((prev) => ({
                ...baselineAfterSave(prev, sent, employmentKnown, sinceKnown),
                ...(employmentKnown && held),
            }));
            queryClient.setQueryData<WorkerContacts>(staffKeys.workerContacts(worker.id), (old) =>
                old ? { ...old, phone: sent.phone, email: sent.email } : old,
            );
            void queryClient.invalidateQueries({ queryKey: staffKeys.workerContacts(worker.id) });
            // The two HR worklists are computed from exactly what this save
            // writes — a filled-in phone leaves «До заповнення», a re-filed
            // trainee leaves «Стажування закінчено» — and they are read on a
            // different screen, so nothing else would tell them.
            void queryClient.invalidateQueries({ queryKey: staffKeys.incompleteWorkers() });
            void queryClient.invalidateQueries({ queryKey: staffKeys.finishedTrainees() });
            // Whatever the form suggested is filed now. The page stays open
            // after a save, and a suggestion still marked as one was withdrawn
            // by the next ordinary post — the field fell back to «Не вказано»
            // over a stored «Стажер», and once «Оновити» had moved the snapshot
            // the next save sent that withdrawal as null (review, 11.09.2026).
            setEmploymentSuggested(false);
            setKindSinceInput(null);
            // A post change applies the new post's base on the server, with
            // the personal overlay wiped or kept as «Змінити посаду?» was
            // answered BEFORE the save (see handleSaveWorker). Here we only
            // report what happened and drop the stale rights matrix.
            const reset = res.data?.rights_reset;
            if (reset) {
                toast.success(rightsResetLine(reset), 8000);
                void queryClient.invalidateQueries({
                    queryKey: staffKeys.workerRights(worker.id),
                });
            }
            if (closeOnSave) onClose();
            loadData();
        },
        onError: (e: Error) => {
            // A similar card refused the rename: its cards join the warning
            // under the name field, and the sentence says who they are.
            const named =
                e instanceof ApiError && nameChanged && !renameAcknowledged
                    ? similarFromRefusal(e.data)
                    : null;
            if (named !== null) setRenameRefusal({ name: nextName, matches: named });
            setModalError(e.message || "Помилка з'єднання з сервером");
        },
    });

    /**
     * «Скасувати останню зміну» (P-154 B2, act 3; B3). No confirmation: typing
     * the change again restores it, and both sentences stay in the journal. The
     * fields and the line are redrawn from the server's answer, never from a
     * guess; a refusal is said in the server's words (invariant 29).
     */
    const undoEmploymentMutation = useMutation({
        mutationFn: () => adminApi.undoEmploymentChange(worker.id),
        onSuccess: (block: EmploymentBlock) => {
            setWorker((prev) => ({ ...prev, ...block }));
            setEditData((prev) => ({ ...prev, employment_kind: block.employment_kind }));
            setKindSinceInput(null);
            setEmploymentSuggested(false);
            setModalError(null);
            void queryClient.invalidateQueries({ queryKey: staffKeys.incompleteWorkers() });
            void queryClient.invalidateQueries({ queryKey: staffKeys.finishedTrainees() });
            toast.success(undoneLine(block.employment_kind, block.employment_kind_since));
            loadData();
        },
        onError: (e: Error) => toast.error(e.message || "Помилка з'єднання з сервером", 6000),
    });

    /**
     * The photograph is stored the moment it is chosen, not by «Зберегти».
     *
     * It has nothing to do with the payroll number or the rates beside it, and
     * a half-filled form must not hold a face hostage — nor should closing the
     * dossier without saving quietly throw one away.
     */
    const photoUploadMutation = useMutation({
        mutationFn: (file: File) => adminApi.uploadWorkerPhoto(worker.id, file),
        onSuccess: (result) => {
            setPhotoVersion(result.version);
            setPhotoCrop(result.crop);
            setCropUnchecked(true);
            setModalError(null);
            void queryClient.invalidateQueries({ queryKey: foremanKeys.workers() });
            loadData();
            toast.success(
                result.bg_removed ? 'Фото оновлено' : 'Фото збережено, але фон прибрати не вдалося',
            );
        },
        onError: (e: Error) => setModalError(e.message || "Помилка з'єднання з сервером"),
    });

    const photoRemoveMutation = useMutation({
        mutationFn: () => adminApi.deleteWorkerPhoto(worker.id),
        onSuccess: () => {
            setPhotoVersion(null);
            setPhotoCrop(undefined);
            setCropUnchecked(false);
            setModalError(null);
            void queryClient.invalidateQueries({ queryKey: foremanKeys.workers() });
            loadData();
            toast.success('Фото видалено');
        },
        onError: (e: Error) => setModalError(e.message || "Помилка з'єднання з сервером"),
    });

    const handleRemovePhoto = async () => {
        const ok = await confirm({
            title: 'Видалити фото?',
            message: `Замість обличчя ${worker.full_name} скрізь будуть ініціали. Можна завантажити нове будь-коли.`,
            confirmLabel: 'Так, видалити',
            danger: true,
        });
        if (ok) photoRemoveMutation.mutate();
    };

    const photoCropMutation = useMutation({
        mutationFn: (box: PhotoCrop) => adminApi.recropWorkerPhoto(worker.id, box),
        onSuccess: (result) => {
            setPhotoVersion(result.version);
            setPhotoCrop(result.crop);
            // The question has been answered by doing something about it.
            setCropUnchecked(false);
            setModalError(null);
            void queryClient.invalidateQueries({ queryKey: foremanKeys.workers() });
            loadData();
            toast.success('Кадр збережено');
        },
        onError: (e: Error) => setModalError(e.message || "Помилка з'єднання з сервером"),
    });

    // «Ш-3»: the archive, the only way off the roster. The dialog asking for
    // the reason is open while `archiveAsked` is true.
    const [archiveAsked, setArchiveAsked] = useState(false);
    const archiveMutation = useMutation({
        mutationFn: (reason: ArchiveChoice) => foremanApi.archiveWorker(worker.id, reason),
        onSuccess: (res, reason) => {
            setArchiveAsked(false);
            onClose();
            void queryClient.invalidateQueries({ queryKey: directorKeys.archivedWorkers() });
            loadData();
            toast.success(
                reason === 'duplicate'
                    ? `${res.data.full_name} — в архіві як дубль реєстрації. Номер ${res.data.unique_code} лишається за карткою.`
                    : `${res.data.full_name} — в архіві. Номер ${res.data.unique_code} лишається за ним.`,
            );
        },
        onError: (e: Error) => {
            setArchiveAsked(false);
            setModalError(e.message || 'Помилка сервера');
        },
    });

    // The draft travels as the mutation's variable rather than being read
    // from state: «Закріпити цей варіант» sets the form and writes it in one
    // tap, and a state update is not visible to a function called in the
    // same handler.
    const overrideMutation = useMutation({
        mutationFn: ({
            day,
            draft,
            reason,
        }: {
            day: string;
            draft: OverrideDraft;
            reason?: string;
        }) =>
            directorApi.overrideDayAttendance(worker.id, day, {
                is_present: draft.is_present,
                hours: draft.is_present ? draft.hours || 0 : 0,
                minutes: draft.is_present ? draft.minutes || 0 : 0,
                absence_reason: draft.is_present ? null : draft.absence_reason || 'sick',
                ...(reason !== undefined ? { confirm_correction: true, reason } : {}),
            }),
        onSuccess: (res, { day, reason }) => {
            setExported(null);
            // A confirmed correction keeps the server's sentence on screen —
            // «файл з'явиться за хвилину» is a state; a plain write names the day.
            if (reason !== undefined) setCorrected(res.message);
            else toast.success(`Явку за ${formatFullDate(day)} записано`);
            setReseedAfterWrite(true);
            void queryClient.invalidateQueries({ queryKey: directorKeys.all });
            loadData();
            // The card is the page («Р-27m»): it stays on the person, and the
            // marks list shows the new mark once the read lands.
            if (closeOnSave) onClose();
        },
        onError: (e: Error, { day, draft }) => {
            const facts = dayExportedFrom(e);
            if (facts) {
                setExported({
                    facts: canSeePay ? facts : withoutPay(facts),
                    refused: { act: 'override', day, draft },
                });
                return;
            }
            setModalError(e.message || 'Помилка перезапису');
        },
    });

    // «Перезаписати і сформувати корекцію №N»: the refused write, resent with
    // the confirmation and the reason.
    const confirmCorrection = (reason: string) => {
        if (!exported) return;
        setModalError(null);
        if (exported.refused.act === 'override') {
            overrideMutation.mutate({
                day: exported.refused.day,
                draft: exported.refused.draft,
                reason,
            });
        } else {
            resetMutation.mutate({ day: exported.refused.day, reason });
        }
    };

    const nextSpec = editData.specialization || '';
    const postChanged = nextSpec !== normalizeRoleKey(worker.specialization);

    /**
     * Whether «Дані» differs from what was loaded (or last saved) — the gate
     * on «Зберегти», as on HR's old «Картка працівника».
     *
     * Values, not a «touched» flag: a field typed back to what it was is no
     * change. Each term is the same comparison the save payload makes for that
     * field, so «Зберегти» is active exactly when pressing it would send
     * something. Contacts count only once their GET has answered — before
     * that the empty boxes and the unknown stored values agree by accident.
     */
    const formDirty =
        postChanged ||
        nameChanged ||
        (editData.unique_code ?? '') !== (worker.unique_code ?? '') ||
        startChanged ||
        sinceChanged ||
        (employmentKnown && nextEmployment !== (worker.employment_kind ?? null)) ||
        kindSinceChanged ||
        editData.is_hidden !== worker.is_hidden ||
        Boolean(editData.is_hidden_from_status) !== Boolean(worker.is_hidden_from_status) ||
        Boolean(editData.show_in_status_when_hidden) !==
            Boolean(worker.show_in_status_when_hidden) ||
        Boolean(editData.can_mark_self) !== Boolean(worker.can_mark_self) ||
        (isStealthed &&
            ((editData.stealth_reason ?? '') !== (worker.stealth_reason ?? '') ||
                (editData.stealth_until ?? null) !== (worker.stealth_until ?? null))) ||
        (!contactsLoading && (nextPhone !== storedPhone || nextEmail !== storedEmail));

    const handleSaveWorker = async () => {
        setModalError(null);
        // Refused here rather than by the server, because the fields are on
        // screen and the person can see which one is wrong. The server still
        // checks: the API is reachable without this dialog.
        const problem = firstError(nameProblem, identityProblem, contactProblem);
        if (problem) return setModalError(problem);
        if (renameShown && !renameAcknowledged) {
            return setModalError(
                'Схожі люди вже є в системі: перевірте їхні картки під ім’ям, а якщо це інша людина — поставте позначку',
            );
        }
        // Since D1 the post carries the base rights, so changing it is a
        // rights event, not a dictionary edit: the server applies the new
        // post's base and ends the person's sessions. Asked BEFORE the save —
        // after it there is nothing left to decline (audit M-3 moved the old
        // question off the «Права» button for the same reason). Since «К-N6»
        // the question is a choice with every exception named, where it used
        // to be a yes/no over «особисті винятки зникнуть».
        if (postChanged) {
            setPostChange({
                exceptions: canAssignRoles
                    ? await fetchRightsExceptions(queryClient, worker.id)
                    : null,
            });
            return;
        }
        saveMutation.mutate(false);
    };

    const answerPostChange = (keepOverrides: boolean) => {
        setPostChange(null);
        saveMutation.mutate(keepOverrides);
    };
    // Built here and drawn by the frame (both of them render
    // `postChangeDialog`), so the question is decided once for the modal and
    // for «Люди» alike.
    const postChangeDialog = postChange
        ? createElement(PostChangeRightsDialog, {
              fullName: worker.full_name,
              fromLabel: worker.specialization ? getRoleLabel(worker.specialization) : 'Без посади',
              toLabel: nextSpec ? getRoleLabel(nextSpec) : 'Без посади',
              isSelf,
              exceptions: postChange.exceptions,
              onApply: () => answerPostChange(false),
              onKeep: () => answerPostChange(true),
              onCancel: () => setPostChange(null),
          })
        : null;

    /**
     * The archive: the person stops being on every roster, and keeps their
     * number. Reversible from «Штат» → «Архів», which is why the dialog is
     * calm and says so. Since «Ш-3» (the owner, 16.10.2026:
     * «ничего не удаляется») it is the only way off the roster — the hard delete beside
     * it, which cascaded the print journal and freed the number, is gone, and
     * a card typed twice is archived under the reason «Дубль реєстрації».
     */
    const handleArchiveWorker = () => {
        setModalError(null);
        if (isFounder) return setModalError('Неможливо архівувати найпершого Творця.');
        setArchiveAsked(true);
    };
    // Built here and drawn by the frame, like `postChangeDialog`.
    const archiveDialog = archiveAsked
        ? createElement(ArchiveWorkerDialog, {
              fullName: worker.full_name,
              message:
                  `Зникне з явки, з ростера і з дошки в цеху. Табельний номер ` +
                  `${worker.unique_code} лишається закріпленим за карткою назавжди — ` +
                  'нікому іншому його видати не можна. Явка, виробіток і журнал друку ' +
                  'залишаються у звітах і у зарплаті. Повернути можна у «Штат» → «Архів».',
              isPending: archiveMutation.isPending,
              onConfirm: (reason: ArchiveChoice) => archiveMutation.mutate(reason),
              onCancel: () => setArchiveAsked(false),
          })
        : null;

    // «ДФ-3», D8: a day nobody marked opens the same form, seeded with the
    // ordinary day. «Оновити» and a reset return the block to the button —
    // both reseed from the marks, and an empty day has none.
    const seedOverride = () => {
        setModalError(null);
        setOverrideData({ is_present: true, hours: 9, minutes: 0, absence_reason: '' });
    };

    const handleOverrideSubmit = () => {
        if (!overrideData) return;
        setModalError(null);
        setCorrected(null);
        overrideMutation.mutate({ day: attDate, draft: overrideData });
    };

    // «Р-22», owner 25.09.2026: picking a foreman's variant by hand IS the
    // director's lock with that variant's values — one mechanism, so the pick
    // stands above the merge rule. It overwrites every foreman's row; a wrong
    // pick is corrected with the override form, not undone to the old marks.
    const handlePickVariant = (draft: OverrideDraft) => {
        setModalError(null);
        setOverrideData(draft);
        setExported(null);
        setCorrected(null);
        overrideMutation.mutate({ day: attDate, draft });
    };

    // The durable change log: who reset or overrode this worker's days.
    // Survives the marks' deletion — that is its whole point.
    // «Р-27m»: today, the last 24 hours; a chosen day, every change whose
    // `work_date` is that day.
    // Today as the panel holds it, so the card and its history never disagree at midnight.
    const { today: panelToday } = usePanelDay();
    const historyDay = attDate === panelToday ? null : attDate;
    const { data: attHistory = [] } = useQuery({
        queryKey: directorKeys.attendanceHistory(worker.id, historyDay),
        queryFn: () => directorApi.getAttendanceHistory(worker.id, historyDay),
    });

    // Named for what the caller does with them rather than for the mutations
    // behind them: a frame should not have to know that «Зберегти» is a
    // `saveMutation` to know that it is in flight.
    return {
        worker,
        editData,
        setEditData,
        /** Merge a section's change back into the edit buffer. */
        patchEdit: (patch: Partial<StaffMember>) => setEditData((prev) => ({ ...prev, ...patch })),
        /**
         * «ДЛ-1a»: the similar cards a rename resembles, for the warning under
         * «Прізвище та ім’я», and the tick that lets «Зберегти» past it.
         */
        rename: {
            shown: renameShown,
            matches: renameRead?.any ? renameRead.matches : (refusedHere ?? []),
            acknowledged: renameAcknowledged,
            onAcknowledge: (next: boolean) => setRenameAckFor(next ? nextName : null),
        },
        /**
         * «Може відмічати себе» for the «Права» tab («Ч-2»): read from and
         * written into the same edit buffer, and saved by the same «Зберегти» —
         * its diff still sends the flag only when it moved. «Поза рейтингом»
         * went with the shop-floor TV board («M2-31»).
         */
        flags: {
            canMarkSelf: Boolean(editData.can_mark_self),
            // The server's `self_mark_is_offered`; the name test is the fallback
            // for an older backend, as «Дані» read it before the move.
            offersSelfMark:
                editData.marks_own_hours ??
                (editData.system_role !== 'worker' && editData.system_role !== 'hr'),
            selfMarkDefault: editData.self_mark_default,
            onChange: (patch: { can_mark_self?: boolean }) =>
                setEditData((prev) => ({ ...prev, ...patch })),
            dirty: Boolean(editData.can_mark_self) !== Boolean(worker.can_mark_self),
            onSave: () => void handleSaveWorker(),
            isSaving: saveMutation.isPending,
        },
        modalError,
        setModalError,
        specOptions,
        currentIsManagement,
        /** Whether to draw «Оформлення» at all — see the flag's own docstring. */
        employmentKnown,
        /** «Посада» changed, with the trainee-post suggestion applied. */
        choosePost,
        /** «Оформлення» changed by hand. */
        chooseEmployment,
        /** The trainee-post line for under «Оформлення», or null. */
        employmentHint,
        /** «Діє з» («Ж-9b»): the shown date, its ceiling and its setter. */
        kindSince,
        kindSinceMax,
        setKindSince: setKindSinceInput,
        /** P-154 B3: the saved state in one line, the date-shift hint, the cancel. */
        employmentLine,
        kindSinceHint,
        canUndoEmployment,
        undoEmployment: () => undoEmploymentMutation.mutate(),
        isUndoingEmployment: undoEmploymentMutation.isPending,
        /** «Фото», ready to spread into DossierPhoto. */
        photo: {
            name: worker.full_name,
            version: photoVersion,
            isBusy: photoUploadMutation.isPending || photoRemoveMutation.isPending,
            onPick: (file: File) => photoUploadMutation.mutate(file),
            onRemove: () => void handleRemovePhoto(),
            awaitingCropCheck: cropUnchecked,
            onAcceptCrop: () => setCropUnchecked(false),
            crop:
                photoVersion === null
                    ? undefined
                    : {
                          sourceUrl: workerPhotoSourceUrl(worker.id, photoVersion),
                          current: photoCrop,
                          isSaving: photoCropMutation.isPending,
                          onSave: (box: PhotoCrop) => photoCropMutation.mutate(box),
                      },
        },

        /** «Контакти», ready to spread into DossierContacts. */
        contacts: {
            phone,
            email,
            phoneError: phoneError(phone),
            emailError: emailError(email),
            isLoading: contactsLoading,
            onPhoneChange: setPhoneDraft,
            onEmailChange: setEmailDraft,
        },
        /** What «ID-код» is wrong about, for the field to say so itself. */
        codeError: identityProblem,
        /** What «Прізвище та ім’я» is wrong about, or null. */
        nameError: nameProblem,
        /** Whether to draw «Працює з» — the column rides on EXPORT_SALARY. */
        sinceKnown,

        activeAttRecord,
        /** «Р-27m»: the marks on screen are still the previous day's. */
        marksPending,
        attHistory,
        /** Whether `attHistory` is a chosen day's whole list, not the last 24 hours. */
        historyByDay: historyDay !== null,
        overrideData,
        setOverrideData: editOverride,
        /** A `day_exported` refusal's facts, for `ExportedDayConfirm`; null when none. */
        exportedFacts: exported?.facts ?? null,
        confirmCorrection,
        isCorrecting: overrideMutation.isPending || resetMutation.isPending,
        /** The server's sentence after a confirmed correction. */
        correctedLine: corrected,
        seedOverride,
        refreshMarks,
        handleResetAttendance,
        isResetting: resetMutation.isPending,
        handleOverrideSubmit,
        ownHoursLocked,
        handlePickVariant,
        isOverriding: overrideMutation.isPending,

        isSelf,
        roleLabelOf,
        /**
         * The named bundle worn ON TOP of the post, or null for the ordinary
         * case of wearing the post's own hidden bundle. Frames append it to
         * the header only when non-null — «post_17» is not a title.
         */
        roleBadge,
        /**
         * Whether the base under the «Права» tab is the POST's own bundle
         * («Л-2d», fix 3).
         *
         * The rights payload can only say the bundle's NAME, and since D1 a
         * post's bundle carries the post's name — so the two kinds print one
         * word. Answered here, from the role code, once for both frames.
         */
        wearsPostBundle: isPostBundle(worker.system_role),
        passwordFormOpen,
        openPasswordForm: () => setPasswordFormOpen(true),
        closePasswordForm: () => setPasswordFormOpen(false),
        changePassword: (current: string, next: string) =>
            changePasswordMutation.mutate({ current, next }),
        isChangingPassword: changePasswordMutation.isPending,
        /**
         * The emergency door, mirroring the rank the service enforces. Drawing
         * it for an HR manager would be a button that only ever answers 403.
         * Rank 5 and up since «Х-2» (07.10.2026).
         */
        canResetPassword: !isSelf && viewerRank >= SUPERVISOR_RANK,
        handleResetPassword,
        isResettingPassword: resetPasswordMutation.isPending,
        /**
         * Whether to offer «Відкрити вікно для пароля» at all.
         *
         * ASSIGN_ROLES, deliberately, and not the rank the reset above needs:
         * the person who made a promotion is the person who should be able to
         * finish it, and requiring rank 6 here would mean a director could
         * appoint an HR manager and then not be able to let her in. WHETHER
         * this particular account is in a state that needs it is decided in
         * «Права» from the rights payload, because that is where the fact is.
         */
        canReopenFirstPassword: !isSelf && canAssignRoles,
        /**
         * Whether to offer «Відчинити вхід без пароля» on a plant account («Х-4c»,
         * 10.10.2026): rank 5 and up on top of ASSIGN_ROLES, mirroring the
         * service. HR holds ASSIGN_ROLES and keeps the partner's hour; the
         * door is the shift lead's and the director's to open.
         */
        canOpenTablet: !isSelf && canAssignRoles && viewerRank >= SUPERVISOR_RANK,
        reopenFirstPassword: () => reopenFirstPasswordMutation.mutate(),
        isReopeningFirstPassword: reopenFirstPasswordMutation.isPending,
        /** The partner's code from the last press, for this person only («СК-32»). */
        firstPasswordCode: revealedCode?.workerId === worker.id ? revealedCode.code : null,
        handleClearTelegram,
        isClearingTelegram: clearTelegramMutation.isPending,

        isFounder,
        handleSaveWorker,
        /** «Дані» holds something unsaved — see `formDirty`. */
        isDirty: formDirty,
        /**
         * «Змінити посаду?» while it is being asked, else null («К-N6»). A
         * ready element rather than props, so each frame draws it with one
         * line and neither can grow its own version of the question.
         */
        postChangeDialog,
        isSaving: saveMutation.isPending,
        handleArchiveWorker,
        /** Which removal is in flight, or null — the two buttons differ by it. */
        isArchiving: archiveMutation.isPending,
        archiveDialog,
    };
}
