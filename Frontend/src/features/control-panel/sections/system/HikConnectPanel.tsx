import { useRef, useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { DoorOpen } from 'lucide-react';

import { ApiError } from '@/api/client';
import {
    directorApi,
    type HikCandidate,
    type HikCatalog,
    type HikFailed,
    type HikPreview,
    type HikReport,
    type HikRetryAll,
    type HikSettingsChange,
    type HikState,
    type HikStranger,
} from '@/api/director.api';
import { directorKeys } from '@/api/queryKeys';
import { ContractMismatchError } from '@/api/validate';
import {
    Button,
    Card,
    CardHeader,
    Input,
    Modal,
    Select,
    Skeleton,
    Switch,
    useToast,
} from '@/components/ui';
import { plural } from '@/lib/plural';
import { compareWorkers, getRoleLabel } from '@/lib/roles';

/**
 * «Hik-Connect» — the plant's staff mirrored into the face-access portal that
 * opens the door («ХК-3», design §4 and amendments B–D, I of 17–18.10.2026).
 *
 * The reconciler is the server's (`services/hik_sync.py`): every ten minutes
 * and after every HR save it walks the staff against the portal. This card
 * only shows where that stands and holds the few decisions a person makes —
 * the switch, the department, the department for leavers, who a stranger in
 * the portal is. Every figure on it is the server's count; the card computes
 * none.
 *
 * Amendment I: the site never grants or picks a level. Access is membership
 * of the department that carries the level, so «Рівень доступу» is only ever
 * read — what the portal shows on the department, as the last run (or
 * «Оновити з Hik») found it — and a department without one is said in the
 * run's own sentence, never patched with a pick.
 *
 * The first-run picture on the plant (amendments B–C) is what this card is
 * laid out for: 94 people adopted from the Excel bridge, the `Prs…` persons
 * in «Невідомі в Hik» (four of them people to link, one to ignore), and 11
 * refused by the plan's cap — so the cap's line and both lists are drawn for
 * those numbers, not only for zeros.
 *
 * Parsed with `validateStrict`, the «Система» rule since «Ш-5».
 */

const VERSION_SENTENCE = 'Картка отримала відповідь іншої версії сайту — перезавантажте сторінку';
const ARCHIVE_HINT = 'потрібен, якщо портал не має терміну дії особи';
const NO_KEYS_CAUSE = 'ключі HIK_APP_KEY / HIK_SECRET_KEY не задані';
const OFF_CAUSE = 'синхронізацію вимкнено';
// How long the card keeps asking after «Синхронізувати зараз» before it stops
// waiting for the run to report. A run over a hundred people is seconds.
const WATCH_MS = 120_000;
const WATCH_EVERY_MS = 2_000;

// The report states that are a fault to repair, not a state to read.
const FAULT_STATES = new Set(['auth_error', 'outage', 'refused', 'no_keys']);
const OK_STATE = 'ok';
// The server's `RETRY_ALL_MAX`: «Повторити всіх» sends a longer list in chunks.
const RETRY_ALL_CHUNK = 500;

// The dry run's acts, grouped by what would happen, in the order a person
// reads the consequences: who gets in, who is renamed, who is shut out, and
// the people the site cannot place.
const ACT_GROUPS: readonly { op: string; title: string }[] = [
    { op: 'add', title: 'Додати в портал' },
    { op: 'adopt', title: 'Прийняти з порталу' },
    { op: 'restore', title: 'Повернути доступ' },
    { op: 'rename', title: 'Перейменувати' },
    { op: 'face', title: 'Обличчя' },
    { op: 'revoke', title: 'Зняти доступ' },
    // Revokes this run will not perform, each under its own heading: counting
    // them under «Зняти доступ» would promise doors that stay open.
    { op: 'revoke_waiting', title: 'Доступ ще не знято — спосіб визначить проба' },
    {
        op: 'revoke_no_way',
        title: 'Немає способу зняти доступ: потрібен підрозділ «Архів» або термін дії особи',
    },
    { op: 'revoke_refused', title: 'Портал відмовив зняти доступ' },
    { op: 'reopened', title: 'Портал знову відкрив доступ — зняти' },
    { op: 'foreign', title: 'Невідомі в порталі' },
    { op: 'absent', title: 'Зникли з порталу' },
];
const OTHER_ACTS = 'Інше';

const KYIV_STAMP = new Intl.DateTimeFormat('uk-UA', {
    timeZone: 'Europe/Kyiv',
    day: '2-digit',
    month: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
});

/** «17.10 12:03» in Kyiv time, whatever the device's own zone. */
const stamp = (iso: string): string => {
    const parts = Object.fromEntries(
        KYIV_STAMP.formatToParts(new Date(iso)).map((part) => [part.type, part.value]),
    );
    return `${parts.day}.${parts.month} ${parts.hour}:${parts.minute}`;
};

const isForeignVersion = (error: unknown): boolean =>
    error instanceof ContractMismatchError || (error instanceof ApiError && error.status === 404);

/** A portal person's name for the card: the code, else the platform's own id. */
const portalLabel = (code: string | null, personId: string | null): string =>
    code ?? (personId ? `ID ${personId}` : 'без ідентифікатора');

const faceWords = (face: boolean | null): string =>
    face === true ? 'обличчя є' : face === false ? 'обличчя немає' : 'обличчя: невідомо';

function reportLine(report: HikReport | null): { text: string; tone: string } {
    if (!report) return { text: 'Остання звірка: ще не було', tone: 'text-ink-muted' };
    const when = report.finished_at ?? report.started_at;
    const prefix = `Остання звірка${when ? `: ${stamp(when)}` : ''}`;
    if (report.state === OK_STATE) {
        return { text: `${prefix} — ${report.message || 'змін немає'}`, tone: 'text-ink' };
    }
    if (FAULT_STATES.has(report.state)) {
        return { text: `${prefix} — помилка: ${report.message}`, tone: 'text-danger' };
    }
    return { text: `${prefix} — ${report.message}`, tone: 'text-warning' };
}

/** What a finished run says in the toast: the act named, or the reason it stopped. */
const finishedToast = (report: HikReport): { ok: boolean; text: string } =>
    report.state === OK_STATE
        ? { ok: true, text: `Доступ синхронізовано: ${report.message || 'змін немає'}` }
        : { ok: false, text: `Звірка зупинилася: ${report.message}` };

/** Why an act's run will not start now, or null when it does. The server wakes
 * a run after a link or a retry, but only an enabled sync with keys runs it. */
const runBlocked = (state: HikState | undefined): string | null =>
    !state
        ? null
        : !state.keys_configured
          ? NO_KEYS_CAUSE
          : !state.settings.enabled
            ? OFF_CAUSE
            : null;

/** The run's own «no level» sentence with the department's name in it. */
const noLevelLine = (state: HikState, name: string | null): string =>
    state.no_level_line.replace('{name}', name ?? '—');

/** The department's level as the card words it: read, never picked (amendment I). */
function levelWords(state: HikState): { text: string; warn: boolean } {
    const s = state.settings;
    if (s.access_level_id) return { text: s.access_level_name ?? s.access_level_id, warn: false };
    if (!s.department_id) return { text: 'спершу оберіть підрозділ', warn: false };
    // Only a run reads the department's level; until one has, nothing is known.
    if (state.last_report?.state === 'no_level') {
        return { text: noLevelLine(state, s.department_name), warn: true };
    }
    return { text: 'прочитає найближча звірка', warn: false };
}

// ---- the counts ----------------------------------------------------------------

function Counts({ state }: { state: HikState }) {
    const c = state.counts;
    if (c.rows === 0) {
        return (
            <p className="text-sm text-ink-muted">
                Звірки ще не було: у штаті {c.staff}, у порталі поки нікого не враховано.
            </p>
        );
    }
    // The design's counts line (§4), as a definition list a phone can wrap
    // instead of one run of middle dots.
    const items: { label: string; value: number; tone?: string | undefined }[] = [
        { label: 'У штаті', value: c.staff },
        { label: 'у Hik', value: c.in_portal },
        { label: 'з доступом', value: c.active },
        { label: 'без доступу', value: c.revoked },
        { label: 'невідомі', value: c.foreign, tone: c.foreign ? 'text-warning' : undefined },
        // The server already folds the staff the portal lost into `pending`.
        { label: 'очікують', value: c.pending },
        { label: 'помилки', value: c.failed, tone: c.failed ? 'text-danger' : undefined },
    ];
    return (
        <dl aria-label="Лічильники" className="flex flex-wrap gap-x-4 gap-y-1 text-sm">
            {items.map((item) => (
                <div key={item.label} className="flex items-baseline gap-1.5">
                    <dt className="text-ink-muted">{item.label}</dt>
                    <dd className={`m-0 font-semibold tabular-nums ${item.tone ?? 'text-ink'}`}>
                        {item.value}
                    </dd>
                </div>
            ))}
        </dl>
    );
}

// ---- settings ------------------------------------------------------------------

interface SettingsDraft {
    departmentId: string;
    archiveId: string;
}

/** A picker's options: the live list when read, else the saved pick alone. */
function optionsOf(
    live: readonly { id: string; name: string }[] | undefined,
    savedId: string | null,
    savedName: string | null,
    none: string,
): { value: string; label: string }[] {
    const rows = live ?? (savedId ? [{ id: savedId, name: savedName ?? savedId }] : []);
    return [{ value: '', label: none }, ...rows.map((row) => ({ value: row.id, label: row.name }))];
}

interface SettingsModalProps {
    state: HikState;
    onClose: () => void;
    onSaved: (answer: HikState) => void;
}

function SettingsModal({ state, onClose, onSaved }: SettingsModalProps) {
    const toast = useToast();
    const saved = state.settings;
    const [draft, setDraft] = useState<SettingsDraft>({
        departmentId: saved.department_id ?? '',
        archiveId: saved.archive_department_id ?? '',
    });
    const [refusal, setRefusal] = useState<string | null>(null);

    const catalog = useQuery({
        queryKey: directorKeys.hikCatalog(),
        queryFn: directorApi.getHikCatalog,
        // Read on «Оновити з Hik» only: every read is a call to the portal.
        enabled: false,
        retry: false,
    });
    const live: HikCatalog | undefined = catalog.data;

    const nameOfDepartment = (id: string): string | null =>
        live?.departments.find((d) => d.id === id)?.name ??
        (id === saved.department_id
            ? saved.department_name
            : id === saved.archive_department_id
              ? saved.archive_department_name
              : null);

    const save = useMutation({
        mutationFn: (change: HikSettingsChange) => directorApi.saveHikSettings(change),
        onSuccess: (answer: HikState) => {
            onSaved(answer);
            toast.success(
                answer.changed
                    ? 'Налаштування Hik-Connect збережено'
                    : 'Налаштування Hik-Connect не змінилися',
            );
            onClose();
        },
        onError: (failure: Error) => {
            // Invariant 29: the dialog stays open on what was refused, and says why.
            const sentence = failure.message || 'Не вдалося зберегти налаштування Hik-Connect';
            setRefusal(sentence);
            toast.error(sentence, 6000);
        },
    });

    const submit = () => {
        setRefusal(null);
        save.mutate({
            enabled: saved.enabled,
            department_id: draft.departmentId || null,
            department_name: draft.departmentId ? nameOfDepartment(draft.departmentId) : null,
            archive_department_id: draft.archiveId || null,
            archive_department_name: draft.archiveId ? nameOfDepartment(draft.archiveId) : null,
        });
    };

    return (
        <Modal
            isOpen
            onClose={onClose}
            title="Налаштування Hik-Connect"
            description="Підрозділи — список з порталу. Сайт їх не створює і не змінює, а рівень доступу лише читає з підрозділу."
            size="md"
            footer={
                <>
                    <Button variant="secondary" onClick={onClose}>
                        Скасувати
                    </Button>
                    <Button variant="success" onClick={submit} isLoading={save.isPending}>
                        Зберегти налаштування
                    </Button>
                </>
            }
        >
            <div className="flex flex-col gap-4">
                <div className="flex flex-col items-start gap-2">
                    <Button
                        variant="secondary"
                        size="sm"
                        isLoading={catalog.isFetching}
                        onClick={() => void catalog.refetch()}
                    >
                        Оновити з Hik
                    </Button>
                    {!live && !catalog.error && (
                        <p className="text-sm text-ink-muted">
                            Списки ще не прочитано — у полях лише збережений вибір.
                        </p>
                    )}
                    {catalog.error && (
                        <p role="alert" className="text-sm text-danger">
                            {catalog.error.message}
                        </p>
                    )}
                </div>

                <Select
                    label="Підрозділ"
                    options={optionsOf(
                        live?.departments,
                        saved.department_id,
                        saved.department_name,
                        'Не вибрано',
                    )}
                    value={draft.departmentId}
                    onChange={(event) => setDraft({ ...draft, departmentId: event.target.value })}
                />

                <DepartmentLevel state={state} departmentId={draft.departmentId} live={live} />

                <Select
                    label="Підрозділ для архівованих"
                    hint={ARCHIVE_HINT}
                    options={optionsOf(
                        live?.departments.filter((d) => d.id !== draft.departmentId),
                        saved.archive_department_id,
                        saved.archive_department_name,
                        'Не вибрано',
                    )}
                    value={draft.archiveId}
                    onChange={(event) => setDraft({ ...draft, archiveId: event.target.value })}
                />

                {refusal && (
                    <p
                        role="alert"
                        className="rounded-md border border-danger/30 bg-danger/10 px-3 py-2 text-sm text-danger"
                    >
                        {refusal}
                    </p>
                )}
            </div>
        </Modal>
    );
}

/**
 * The picked department's level, read only (amendment I). From the live list
 * when «Оновити з Hik» was pressed; else what the last run stored for the
 * saved department; a new pick not yet read says so.
 */
function DepartmentLevel({
    state,
    departmentId,
    live,
}: {
    state: HikState;
    departmentId: string;
    live: HikCatalog | undefined;
}) {
    if (!departmentId) return null;
    const department = live?.departments.find((d) => d.id === departmentId);
    let text: string;
    let warn = false;
    if (department) {
        if (!department.level_known) {
            text = 'портал не сказав, чи має підрозділ рівень — це прочитає звірка';
        } else if (department.level_id) {
            text = department.level_name ?? department.level_id;
        } else {
            text = noLevelLine(state, department.name);
            warn = true;
        }
    } else if (departmentId === state.settings.department_id) {
        ({ text, warn } = levelWords(state));
    } else {
        text = 'прочитає звірка після збереження — або натисніть «Оновити з Hik»';
    }
    return (
        <div className="flex flex-col gap-1 text-sm">
            <p className="m-0 text-ink-muted">Рівень доступу підрозділу</p>
            <p
                role={warn ? 'alert' : undefined}
                className={`m-0 ${warn ? 'text-warning' : 'text-ink'}`}
            >
                {text}
            </p>
            <p className="m-0 text-xs text-ink-muted">
                Рівень, який портал показує на підрозділі. Сайт його не вибирає і не призначає
                окремій особі.
            </p>
        </div>
    );
}

// ---- «Зв'язати з …» --------------------------------------------------------------

interface LinkModalProps {
    stranger: HikStranger;
    candidates: HikCandidate[];
    /** Why the woken run will not start, or null when it does. */
    blocked: string | null;
    onClose: () => void;
    onLinked: () => void;
}

function LinkModal({ stranger, candidates, blocked, onClose, onLinked }: LinkModalProps) {
    const toast = useToast();
    const [query, setQuery] = useState('');
    const [picked, setPicked] = useState('');
    const [refusal, setRefusal] = useState<string | null>(null);
    const label = portalLabel(stranger.code, stranger.person_id);

    const needle = query.trim().toLocaleLowerCase('uk');
    const shown = [...candidates]
        .sort(compareWorkers)
        .filter(
            (c) =>
                needle === '' ||
                c.full_name.toLocaleLowerCase('uk').includes(needle) ||
                c.unique_code.includes(needle) ||
                String(c.id) === picked,
        );

    const link = useMutation({
        mutationFn: (workerId: number) => directorApi.linkHikPerson(stranger.id, workerId),
        onSuccess: (_answer, workerId) => {
            const who = candidates.find((c) => c.id === workerId)?.full_name ?? '';
            // The link names who the person is; the run settles their door.
            toast.success(
                blocked
                    ? `Зв'язано: ${who} ↔ ${label}. Звірку не запущено — ${blocked}`
                    : `Зв'язано: ${who} ↔ ${label} — звірку запущено`,
            );
            onLinked();
            onClose();
        },
        onError: (failure: Error) => {
            const sentence = failure.message || 'Не вдалося зв’язати запис порталу';
            setRefusal(sentence);
            toast.error(sentence, 6000);
        },
    });

    return (
        <Modal
            isOpen
            onClose={onClose}
            title={`Зв'язати «${stranger.name || label}» з працівником`}
            description={`${label} · ${faceWords(stranger.face)}. Запис і обличчя в порталі залишаться — сайт лише запам'ятає, хто це.`}
            size="md"
            footer={
                <>
                    <Button variant="secondary" onClick={onClose}>
                        Скасувати
                    </Button>
                    <Button
                        variant="success"
                        disabled={picked === ''}
                        isLoading={link.isPending}
                        onClick={() => {
                            setRefusal(null);
                            link.mutate(Number(picked));
                        }}
                    >
                        Зв'язати
                    </Button>
                </>
            }
        >
            <div className="flex flex-col gap-4">
                <Input
                    label="Пошук"
                    placeholder="Прізвище або табельний номер"
                    value={query}
                    onChange={(event) => setQuery(event.target.value)}
                />
                {candidates.length === 0 ? (
                    <p className="text-sm text-ink-muted">
                        Усі працівники вже мають запис у порталі — зв'язувати нема з ким.
                    </p>
                ) : (
                    <Select
                        label="Працівник"
                        hint="Лише ті, кого в порталі ще немає"
                        options={[
                            {
                                value: '',
                                label: shown.length ? 'Оберіть людину' : 'Нікого не знайдено',
                            },
                            ...shown.map((c) => ({
                                value: String(c.id),
                                label: `${c.full_name} · ${c.unique_code}${
                                    c.specialization ? ` · ${getRoleLabel(c.specialization)}` : ''
                                }`,
                            })),
                        ]}
                        value={picked}
                        onChange={(event) => setPicked(event.target.value)}
                    />
                )}
                {refusal && (
                    <p
                        role="alert"
                        className="rounded-md border border-danger/30 bg-danger/10 px-3 py-2 text-sm text-danger"
                    >
                        {refusal}
                    </p>
                )}
            </div>
        </Modal>
    );
}

// ---- «Що буде зроблено» ---------------------------------------------------------

function PreviewBody({ preview, waiting }: { preview: HikPreview; waiting: number }) {
    if (preview.acts.length === 0) {
        if (preview.report.state === OK_STATE && waiting > 0) {
            // The refused climb a ladder and are not in this run's acts: «all
            // matches» would hide them.
            return (
                <p className="text-sm text-ink">
                    Нових дій немає; {waiting}{' '}
                    {plural(waiting, 'особа чекає', 'особи чекають', 'осіб чекають')} наступної
                    спроби
                </p>
            );
        }
        return preview.report.state === OK_STATE ? (
            <p className="text-sm text-ink">Все збігається, робити нічого</p>
        ) : (
            <p role="alert" className="text-sm text-warning">
                {preview.report.message}
            </p>
        );
    }
    const known = new Set(ACT_GROUPS.map((group) => group.op));
    const groups = [
        ...ACT_GROUPS.map((group) => ({
            title: group.title,
            acts: preview.acts.filter((act) => act.op === group.op),
        })),
        { title: OTHER_ACTS, acts: preview.acts.filter((act) => !known.has(act.op)) },
    ].filter((group) => group.acts.length > 0);
    return (
        <div className="flex flex-col gap-4">
            {preview.report.state !== OK_STATE && (
                <p role="alert" className="text-sm text-warning">
                    {preview.report.message}
                </p>
            )}
            {groups.map((group) => (
                <section key={group.title} aria-label={group.title} className="flex flex-col gap-1">
                    <h3 className="text-sm font-semibold text-ink">
                        {group.title}: {group.acts.length}
                    </h3>
                    <ul className="m-0 flex max-h-60 list-none flex-col gap-0.5 overflow-y-auto p-0 text-sm text-ink-muted">
                        {group.acts.map((act, index) => (
                            <li key={`${act.op}-${act.code}-${index}`} className="break-words">
                                {act.line}
                            </li>
                        ))}
                    </ul>
                </section>
            ))}
        </div>
    );
}

function PreviewModal({ waiting, onClose }: { waiting: number; onClose: () => void }) {
    const preview = useQuery({
        queryKey: directorKeys.hikPreview(),
        queryFn: directorApi.getHikPreview,
        // Every opening is a fresh read of the portal; nothing is kept between.
        gcTime: 0,
        retry: false,
    });
    return (
        <Modal
            isOpen
            onClose={onClose}
            title="Що буде зроблено"
            description="Портал прочитано, нічого не записано — ні в портал, ні на сайт."
            size="lg"
            footer={
                <Button variant="secondary" onClick={onClose}>
                    Закрити
                </Button>
            }
        >
            {preview.isLoading && <Skeleton lines={4} />}
            {preview.error && (
                <p role="alert" className="text-sm text-danger">
                    {preview.error.message || 'Не вдалося прочитати портал — спробуйте ще раз'}
                </p>
            )}
            {preview.data && <PreviewBody preview={preview.data} waiting={waiting} />}
        </Modal>
    );
}

// ---- the lists -------------------------------------------------------------------

function StrangerRow({
    stranger,
    onLink,
    onIgnore,
    ignoring,
}: {
    stranger: HikStranger;
    onLink: () => void;
    /** Absent for an ignored row: it can only be linked, which undoes the ignore. */
    onIgnore?: (() => void) | undefined;
    ignoring?: boolean;
}) {
    return (
        <li className="flex flex-col gap-2 border-t border-line py-3 first:border-t-0 md:flex-row md:items-center md:justify-between">
            <div className="min-w-0">
                <p className="m-0 font-medium text-ink">{stranger.name || '—'}</p>
                <p className="m-0 text-sm text-ink-muted">
                    {portalLabel(stranger.code, stranger.person_id)} · {faceWords(stranger.face)}
                </p>
            </div>
            <div className="flex flex-col gap-2 sm:flex-row">
                <Button size="sm" variant="secondary" onClick={onLink}>
                    Зв'язати з …
                </Button>
                {onIgnore && (
                    <Button
                        size="sm"
                        variant="ghost"
                        isLoading={ignoring === true}
                        onClick={onIgnore}
                    >
                        Ігнорувати
                    </Button>
                )}
            </div>
        </li>
    );
}

function FailedRow({
    row,
    onRetry,
    retrying,
}: {
    row: HikFailed;
    onRetry: () => void;
    retrying: boolean;
}) {
    const next = row.next_attempt_at
        ? `наступна спроба ${stamp(row.next_attempt_at)}`
        : 'наступна спроба — з найближчою звіркою';
    return (
        <li className="flex flex-col gap-2 border-t border-line py-3 first:border-t-0 md:flex-row md:items-center md:justify-between">
            <div className="min-w-0">
                <p className="m-0 font-medium text-ink">
                    {row.full_name}{' '}
                    <span className="font-normal text-ink-muted">
                        {portalLabel(row.code, row.person_id)}
                    </span>
                </p>
                <p className="m-0 break-words text-sm text-danger">{row.error}</p>
                <p className="m-0 text-xs text-ink-muted">
                    Спроб: {row.attempts} · {next}
                </p>
            </div>
            <Button size="sm" variant="secondary" isLoading={retrying} onClick={onRetry}>
                Повторити
            </Button>
        </li>
    );
}

// ---- the card --------------------------------------------------------------------

export default function HikConnectPanel() {
    const toast = useToast();
    const queryClient = useQueryClient();
    const [settingsOpen, setSettingsOpen] = useState(false);
    const [previewOpen, setPreviewOpen] = useState(false);
    const [linking, setLinking] = useState<HikStranger | null>(null);

    // After «Синхронізувати зараз» the card asks again every two seconds until
    // the report it started from is replaced, then says what the run did.
    // A ref, not state: it is read by the query's own callbacks, never in render.
    const watch = useRef<{ since: string | null; until: number } | null>(null);

    const { data, isLoading, error } = useQuery({
        queryKey: directorKeys.hikState(),
        queryFn: async () => {
            const answer = await directorApi.getHikState();
            const watching = watch.current;
            if (watching) {
                const last = answer.last_report;
                if (last?.finished_at && last.finished_at !== watching.since) {
                    watch.current = null;
                    const said = finishedToast(last);
                    if (said.ok) toast.success(said.text);
                    else toast.error(said.text, 8000);
                } else if (Date.now() > watching.until) {
                    watch.current = null;
                }
            }
            return answer;
        },
        refetchInterval: () => (watch.current ? WATCH_EVERY_MS : false),
    });

    const startWatching = (from: HikState | undefined) => {
        watch.current = {
            since: from?.last_report?.finished_at ?? null,
            until: Date.now() + WATCH_MS,
        };
    };
    const refresh = () => queryClient.invalidateQueries({ queryKey: directorKeys.hikState() });

    const toggle = useMutation({
        mutationFn: (enabled: boolean) => {
            const s = (data as HikState).settings;
            return directorApi.saveHikSettings({
                enabled,
                department_id: s.department_id,
                department_name: s.department_name,
                archive_department_id: s.archive_department_id,
                archive_department_name: s.archive_department_name,
            });
        },
        onSuccess: (answer: HikState, enabled) => {
            if (enabled) startWatching(data);
            queryClient.setQueryData(directorKeys.hikState(), answer);
            toast.success(
                enabled
                    ? 'Синхронізацію увімкнено — звірку запущено'
                    : 'Синхронізацію вимкнено — портал більше не змінюється',
            );
        },
        onError: (failure: Error) =>
            toast.error(failure.message || 'Не вдалося змінити перемикач синхронізації', 6000),
    });

    const sync = useMutation({
        mutationFn: directorApi.runHikSync,
        onSuccess: (answer) => {
            startWatching(data);
            toast.info(answer.message);
            void refresh();
        },
        onError: (failure: Error) =>
            toast.error(failure.message || 'Не вдалося запустити звірку', 6000),
    });

    const ignore = useMutation({
        mutationFn: (stranger: HikStranger) => directorApi.ignoreHikPerson(stranger.id),
        onSuccess: (_answer, stranger) => {
            toast.success(
                `${stranger.name || portalLabel(stranger.code, stranger.person_id)} ігнорується`,
            );
            void refresh();
        },
        onError: (failure: Error) =>
            toast.error(failure.message || 'Не вдалося позначити запис як ігнорований', 6000),
    });

    const blocked = runBlocked(data);
    // What a retry says: the run it starts, or the cause it cannot.
    const retried = (who: string): string =>
        blocked
            ? `${who}: повторна спроба буде з першою звіркою, але зараз її не запущено — ${blocked}`
            : `${who}: повторна спроба — звірку запущено`;

    const retry = useMutation({
        mutationFn: (row: HikFailed) => directorApi.retryHikPerson(row.id),
        onSuccess: (_answer, row) => {
            if (!blocked) startWatching(data);
            toast.success(retried(row.full_name));
            void refresh();
        },
        onError: (failure: Error) =>
            toast.error(failure.message || 'Не вдалося повторити спробу', 6000),
    });

    // «Повторити всіх» under the cap: one request per chunk of the server's
    // limit (one in practice), one run woken each; the counts are summed. A
    // refused row — or every row of a chunk the server did not take — is named,
    // never reported as done (invariant 29).
    const retryAll = useMutation({
        mutationFn: async (rows: HikFailed[]): Promise<HikRetryAll> => {
            const total: HikRetryAll = { retried: 0, refused: [] };
            for (let start = 0; start < rows.length; start += RETRY_ALL_CHUNK) {
                const chunk = rows.slice(start, start + RETRY_ALL_CHUNK);
                try {
                    const answer = await directorApi.retryAllHikPersons(chunk.map((r) => r.id));
                    total.retried += answer.retried;
                    total.refused.push(...answer.refused);
                } catch (failure) {
                    const reason = (failure as Error).message || 'Не вдалося повторити спробу';
                    total.refused.push(
                        ...chunk.map((r) => ({ id: r.id, name: r.full_name, reason })),
                    );
                }
            }
            return total;
        },
        onSuccess: ({ retried: done, refused }) => {
            if (done > 0) {
                if (!blocked) startWatching(data);
                toast.success(retried(`${done} ${plural(done, 'особа', 'особи', 'осіб')}`));
            }
            if (refused.length > 0) {
                toast.error(
                    `Не повторено: ${refused.map((r) => `${r.name}: ${r.reason}`).join('; ')}`,
                    8000,
                );
            }
            void refresh();
        },
        onError: (failure: Error) =>
            toast.error(failure.message || 'Не вдалося повторити спроби', 6000),
    });

    const settings = data?.settings;
    // Why the switch cannot be turned on, said beside it rather than a silent
    // no — and only while it is off: a switch already on is not «cannot».
    const switchReason =
        data && settings && !settings.enabled && !data.keys_configured
            ? 'Без ключів увімкнути не можна'
            : undefined;
    const switchWords =
        switchReason ??
        (settings?.enabled
            ? data?.keys_configured
                ? 'Звірка кожні 10 хвилин і після кожного збереження картки'
                : 'Увімкнено, але без ключів звірка не виконується'
            : 'Портал не змінюється, поки перемикач вимкнено');
    const syncReason = !data
        ? undefined
        : !data.keys_configured
          ? 'Звірка неможлива без ключів'
          : !settings?.enabled
            ? 'Увімкніть синхронізацію, щоб звірити'
            : undefined;
    const report = reportLine(data?.last_report ?? null);
    const level = data ? levelWords(data) : null;
    const capped = data?.failed.filter((row) => row.cap) ?? [];
    const refusedRows = data?.failed.filter((row) => !row.cap) ?? [];

    return (
        <Card padding="lg">
            <CardHeader
                title={
                    <span className="flex items-center gap-2">
                        <DoorOpen size={16} aria-hidden="true" />
                        Hik-Connect
                    </span>
                }
                subtitle="Штат сайту в порталі, що відкриває двері заводу: додає новачків, знімає доступ тим, хто пішов"
            />

            {isLoading && <Skeleton lines={4} />}

            {!isLoading && !data && error && (
                <div
                    role="alert"
                    className="flex flex-col items-start gap-3 rounded-lg border border-warning/30 bg-warning/10 px-4 py-3 text-sm text-ink"
                >
                    <p>
                        {isForeignVersion(error)
                            ? VERSION_SENTENCE
                            : error.message ||
                              'Не вдалося прочитати стан Hik-Connect: сервер не відповів. Оновіть сторінку.'}
                    </p>
                    {isForeignVersion(error) && (
                        <Button
                            size="sm"
                            variant="secondary"
                            onClick={() => window.location.reload()}
                        >
                            Перезавантажити сторінку
                        </Button>
                    )}
                </div>
            )}

            {data && settings && (
                <div className="flex flex-col gap-6">
                    {/* The state: keys, the switch, the last run. */}
                    <section aria-label="Стан" className="flex flex-col gap-3">
                        {data.keys_configured ? (
                            <p className="text-sm text-ink-muted">Ключі API: задані</p>
                        ) : (
                            <p
                                role="alert"
                                className="rounded-md border border-warning/30 bg-warning/10 px-3 py-2 text-sm text-ink"
                            >
                                Ключі HIK_APP_KEY / HIK_SECRET_KEY не задані — додайте їх у GitHub
                                Secrets і зробіть деплой
                            </p>
                        )}
                        {data.quarantine && (
                            <p className="rounded-md border border-warning/30 bg-warning/10 px-3 py-2 text-sm text-ink">
                                Резервний сервер (QUARANTINE=1): до Hik-Connect нічого не
                                надсилається
                            </p>
                        )}
                        <Switch
                            checked={settings.enabled}
                            onChange={(next) => toggle.mutate(next)}
                            disabled={
                                toggle.isPending ||
                                (!settings.enabled && switchReason !== undefined)
                            }
                            label="Синхронізація увімкнена"
                            description={switchWords}
                        />
                        <p className={`text-sm ${report.tone}`}>{report.text}</p>
                    </section>

                    {/* The two picks and the department's level, read-only here. */}
                    <section aria-label="Налаштування" className="flex flex-col gap-2">
                        <dl className="m-0 grid grid-cols-1 gap-x-6 gap-y-1 text-sm md:grid-cols-[max-content_1fr]">
                            <dt className="text-ink-muted">Підрозділ</dt>
                            <dd className="m-0 text-ink">
                                {settings.department_name ?? 'не вибрано'}
                            </dd>
                            <dt className="text-ink-muted">Рівень доступу</dt>
                            <dd className={`m-0 ${level?.warn ? 'text-warning' : 'text-ink'}`}>
                                {level?.text}
                            </dd>
                            <dt className="text-ink-muted">Підрозділ для архівованих</dt>
                            <dd className="m-0 text-ink">
                                {settings.archive_department_name ?? 'не вибрано'}
                            </dd>
                        </dl>
                        <div>
                            <Button
                                size="sm"
                                variant="secondary"
                                onClick={() => setSettingsOpen(true)}
                            >
                                Змінити налаштування
                            </Button>
                        </div>
                    </section>

                    <section aria-label="Підсумок" className="flex flex-col gap-3">
                        <Counts state={data} />
                        {data.cap && (
                            <div className="flex flex-col gap-1 rounded-md border border-warning/30 bg-warning/10 px-3 py-2 text-sm">
                                <p className="m-0 font-semibold text-ink">
                                    Не синхронізовано через ліміт плану: {data.cap.count}
                                </p>
                                <p className="m-0 break-words text-ink">{data.cap.sentence}</p>
                                <p className="m-0 text-ink-muted">{data.cap.pointer}</p>
                                {capped.length > 0 && (
                                    <>
                                        {/* Names only: eleven identical refusals as rows
                                            were a screen and a half at 375 px. */}
                                        <p className="m-0 break-words text-ink">
                                            {capped.map((row) => row.full_name).join(', ')}
                                        </p>
                                        <div className="pt-1">
                                            <Button
                                                size="sm"
                                                variant="secondary"
                                                isLoading={retryAll.isPending}
                                                onClick={() => retryAll.mutate(capped)}
                                            >
                                                Повторити всіх
                                            </Button>
                                        </div>
                                    </>
                                )}
                            </div>
                        )}
                    </section>

                    <section aria-labelledby="hik-foreign" className="flex flex-col gap-1">
                        <h4 id="hik-foreign" className="text-sm font-semibold text-ink">
                            Невідомі в Hik: {data.foreign.length}
                        </h4>
                        {data.foreign.length === 0 ? (
                            <p className="text-sm text-ink-muted">
                                У порталі немає людей, яких сайт не знає
                            </p>
                        ) : (
                            <>
                                <p className="text-sm text-ink-muted">
                                    Люди в порталі без картки на сайті. Працівника — зв'яжіть (його
                                    обличчя залишиться); стороннього — ігноруйте.
                                </p>
                                <ul className="m-0 list-none p-0">
                                    {data.foreign.map((stranger) => (
                                        <StrangerRow
                                            key={stranger.id}
                                            stranger={stranger}
                                            onLink={() => setLinking(stranger)}
                                            onIgnore={() => ignore.mutate(stranger)}
                                            ignoring={
                                                ignore.isPending &&
                                                ignore.variables?.id === stranger.id
                                            }
                                        />
                                    ))}
                                </ul>
                            </>
                        )}
                        {data.ignored.length > 0 && (
                            <>
                                <p className="mt-2 text-sm text-ink-muted">
                                    Ігноруються: {data.ignored.length}. Зв'язування знімає
                                    ігнорування.
                                </p>
                                <ul className="m-0 list-none p-0">
                                    {data.ignored.map((stranger) => (
                                        <StrangerRow
                                            key={stranger.id}
                                            stranger={stranger}
                                            onLink={() => setLinking(stranger)}
                                        />
                                    ))}
                                </ul>
                            </>
                        )}
                    </section>

                    <section aria-labelledby="hik-failed" className="flex flex-col gap-1">
                        <h4 id="hik-failed" className="text-sm font-semibold text-ink">
                            Помилки: {refusedRows.length}
                        </h4>
                        {refusedRows.length === 0 ? (
                            <p className="text-sm text-ink-muted">
                                {capped.length > 0
                                    ? 'Інших відмов немає — лише ліміт плану, вище'
                                    : 'Портал нікому не відмовив'}
                            </p>
                        ) : (
                            <ul className="m-0 list-none p-0">
                                {refusedRows.map((row) => (
                                    <FailedRow
                                        key={row.id}
                                        row={row}
                                        onRetry={() => retry.mutate(row)}
                                        retrying={retry.isPending && retry.variables?.id === row.id}
                                    />
                                ))}
                            </ul>
                        )}
                    </section>

                    <section aria-label="Дії" className="flex flex-col gap-2">
                        <div className="flex flex-col gap-2 sm:flex-row">
                            <Button variant="secondary" onClick={() => setPreviewOpen(true)}>
                                Що буде зроблено
                            </Button>
                            <Button
                                variant="success"
                                isLoading={sync.isPending}
                                disabled={syncReason !== undefined}
                                onClick={() => sync.mutate()}
                            >
                                Синхронізувати зараз
                            </Button>
                        </div>
                        {syncReason && <p className="text-sm text-ink-muted">{syncReason}</p>}
                    </section>
                </div>
            )}

            {settingsOpen && data && (
                <SettingsModal
                    state={data}
                    onClose={() => setSettingsOpen(false)}
                    onSaved={(answer) => {
                        if (answer.changed && answer.settings.enabled) startWatching(data);
                        queryClient.setQueryData(directorKeys.hikState(), answer);
                    }}
                />
            )}
            {previewOpen && (
                <PreviewModal
                    waiting={data?.failed.length ?? 0}
                    onClose={() => setPreviewOpen(false)}
                />
            )}
            {linking && data && (
                <LinkModal
                    stranger={linking}
                    candidates={data.candidates}
                    blocked={blocked}
                    onClose={() => setLinking(null)}
                    onLinked={() => {
                        if (!blocked) startWatching(data);
                        void refresh();
                    }}
                />
            )}
        </Card>
    );
}
