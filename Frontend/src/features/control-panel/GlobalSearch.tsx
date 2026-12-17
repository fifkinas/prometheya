import { useMemo, useRef, useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useNavigate } from 'react-router-dom';

import type { StaffMember } from '@/api/admin.api';
import { assistantApi } from '@/api/assistant.api';
import { devicesApi } from '@/api/devices.api';
import { directorApi, type Material } from '@/api/director.api';
import { staffApi } from '@/api/staff.api';
import { assistantKeys, directorKeys, staffKeys } from '@/api/queryKeys';
import { EmptyState, Input, Modal } from '@/components/ui';
import { compareWorkers } from '@/lib/roles';
import SearchAnswer from '@/features/assistant/SearchAnswer';
import { EVERYDAY } from '@/features/assistant/presets';
import { QUESTION_LIMIT } from '@/features/assistant/useHandedQuestion';
import { useSpecLabels } from '@/features/staff/useSpecLabels';

import type { TabId } from './nav';
import { sectionLabel } from '@/features/panel/sections';
import { KIND_WORD } from './sections/devices/words';

/** Where a hit lives, and what has to happen to get there. */
export interface SearchTarget {
    section: TabId;
    /** Set on a person: «Люди» opens with them already selected. */
    workerId?: number;
}

interface Hit extends SearchTarget {
    /** Unique across every kind, for the key and the keyboard cursor. */
    id: string;
    title: string;
    /** The second line: payroll number, stock left, how many hold the post. */
    hint: string;
}

interface GlobalSearchProps {
    isOpen: boolean;
    onClose: () => void;
    /** Already on screen from the dashboard query — searched for free. */
    workers: StaffMember[];
    materials: Material[];
    /** Everything this viewer is allowed to hold; results outside are not offered. */
    permissions: string[];
    /**
     * The sections this viewer's nav draws. A result lands in a section, so a
     * section the bundle was narrowed away from («Р-16») offers no results even
     * where the right behind it is held. Absent reads as «every section».
     */
    sections?: readonly TabId[];
    onGo: (target: SearchTarget) => void;
    /**
     * «ПМ-2f» (plan P-199 D2): given only to a session whose «Асистент» is
     * open and configured. Without it there is no row and no sentence about
     * the assistant, never a disabled row. «ПМ-3» A7: the row asks here and
     * the answer is drawn in this window; this opens its conversation in
     * «Асистент» («Продовжити в «Асистенті»»).
     */
    onContinue?: (threadId: number) => void;
}

/** The start of the row that hands the query to the assistant (D3). */
export const ASK_ROW = 'Запитати асистента';
/** The row's second line (A7): asked with the first preset, only by a press on the row. */
export const ASK_HINT = "Відповідь «Повсякденних задач» з'явиться тут, у вікні пошуку.";
/** Added to the opening state for a session that may ask (D3). */
export const ASK_INVITE = 'Питання словами можна передати асистенту.';
const OPENING =
    'Введіть частину назви або прізвища: знайдемо людину, батарею, матеріал, посаду чи принтер і одразу відкриємо потрібний розділ.';
/** Two letters are a fragment of a surname, not a question. */
const ASK_MIN = 3;
/** The query as the row quotes it; the whole of it is what is handed over. */
const ASK_SHOWN = 80;

const quoted = (text: string) =>
    text.length > ASK_SHOWN ? `${text.slice(0, ASK_SHOWN - 1)}…` : text;

/** Ukrainian folds through the locale, never through code points. */
const fold = (value: string) => value.toLocaleLowerCase('uk');

/**
 * Six per kind.
 *
 * The list is read by eye, and a hundred surnames under «Люди» is the same
 * problem the palette exists to solve. Narrowing the query is the answer, and
 * the count line says when there is more to narrow.
 */
const PER_KIND = 6;

/**
 * «Знайти будь-що» — one box across the whole control panel (C-13).
 *
 * Nine sections, and the only search in any of them was inside «Люди». A
 * battery, a material, a post or a printer could be found only by knowing
 * which section holds it and opening that one first — which is knowledge about
 * how the panel is built, not about the plant.
 *
 * People and materials are already in memory from the dashboard query. The
 * other three are fetched on the first open and then shared with the sections
 * that draw them, because the keys are the same ones those sections use.
 * Nothing is requested for a viewer who never opens the palette, and nothing
 * is requested behind a permission they do not hold — a 403 in the console is
 * how the last version of this idea got noticed.
 */
export default function GlobalSearch({
    isOpen,
    onClose,
    workers,
    materials,
    permissions,
    sections,
    onGo,
    onContinue,
}: GlobalSearchProps) {
    const [query, setQuery] = useState('');
    const [cursor, setCursor] = useState(0);
    // «ПМ-3» A7: the row is reached by the arrows, never by a stray Enter. The
    // cursor may stand on it only after an arrow put it there; Enter in the
    // field otherwise sends nothing, because surnames are typed there.
    const [armed, setArmed] = useState(false);
    const [answered, setAnswered] = useState<number | null>(null);
    const queryClient = useQueryClient();
    const listRef = useRef<HTMLDivElement>(null);

    const opens = (section: TabId) => !sections || sections.includes(section);
    const can = (permission: string, section: TabId) =>
        permissions.includes(permission) && opens(section);
    const canSeePeople = can('view_all_logs', 'people');
    const canSeeBatteries = can('view_all_logs', 'batteries');
    const canSeeWarehouse = can('view_warehouse', 'warehouse');
    const canSeePosts = can('manage_posts', 'main');
    const canSeePrinters = can('manage_printers', 'printers');
    const canSeeDevices = can('manage_devices', 'devices');

    const { data: batteries = [] } = useQuery({
        queryKey: directorKeys.batteries(),
        queryFn: () => directorApi.getBatteries(),
        enabled: isOpen && canSeeBatteries,
    });

    const { data: posts = [] } = useQuery({
        queryKey: staffKeys.specializationDictionary(),
        queryFn: staffApi.getSpecializationDictionary,
        enabled: isOpen && canSeePosts,
    });

    const { data: printerData } = useQuery({
        queryKey: staffKeys.printers(),
        queryFn: staffApi.getPrinters,
        enabled: isOpen && canSeePrinters,
    });

    // «С-3»: a PC by its site name or hostname, a device by its name, serial
    // or the maker's words — the serial is what somebody reads off a scanner's
    // sticker when it stops working.
    const { data: devicePage } = useQuery({
        queryKey: staffKeys.devices(),
        queryFn: devicesApi.getDevices,
        enabled: isOpen && canSeeDevices,
    });

    // The post under a name in the results. Gated like everything else in this
    // component — nothing is requested for a viewer who never opens the
    // palette, and the hook adds the permission check of its own. It is NOT the
    // `posts` query above: that one lists the dictionary as its own section and
    // rides on manage_posts, which most people who search for a surname do not
    // hold.
    const specLabel = useSpecLabels({ enabled: isOpen });

    const groups = useMemo(() => {
        const needle = fold(query.trim());
        if (!needle) return [];

        const found: { section: TabId; hits: Hit[]; total: number }[] = [];
        const add = (section: TabId, all: Hit[]) => {
            if (all.length > 0)
                found.push({ section, hits: all.slice(0, PER_KIND), total: all.length });
        };

        if (canSeePeople) {
            // Sorted the way people are sorted everywhere else — post, surname,
            // id — rather than by how well the substring matched. A list that
            // reorders itself by relevance is a list nobody can learn.
            add(
                'people',
                [...workers]
                    .filter(
                        (w) =>
                            fold(w.full_name).includes(needle) ||
                            fold(w.unique_code).includes(needle),
                    )
                    .sort(compareWorkers)
                    .map((w) => ({
                        id: `person-${w.id}`,
                        title: w.full_name,
                        hint: `${specLabel(w.specialization)} · таб. ${w.unique_code}`,
                        section: 'people' as const,
                        workerId: w.id,
                    })),
            );
        }

        if (canSeeBatteries) {
            add(
                'batteries',
                batteries
                    .filter((b) => fold(b.name).includes(needle))
                    .map((b) => ({
                        id: `battery-${b.id}`,
                        title: b.name,
                        hint: b.is_active ? `Норма ${b.norm} шт` : 'Виведена з ужитку',
                        section: 'batteries' as const,
                    })),
            );
        }

        if (canSeeWarehouse) {
            add(
                'warehouse',
                materials
                    .filter((m) => fold(m.name).includes(needle))
                    .map((m) => ({
                        id: `material-${m.id}`,
                        title: m.name,
                        hint: `Залишок ${m.current_stock} ${m.unit}`,
                        section: 'warehouse' as const,
                    })),
            );
        }

        if (canSeePosts) {
            // «Огляд», because that is where «Довідник посад» folds out. Saying
            // so is the whole point: the section is the answer, not a detour.
            add(
                'main',
                posts
                    .filter((p) => fold(p.label).includes(needle) || fold(p.value).includes(needle))
                    .map((p) => ({
                        id: `post-${p.id}`,
                        title: p.label,
                        hint: p.is_retired ? 'Посада виведена' : 'Довідник посад',
                        section: 'main' as const,
                    })),
            );
        }

        if (canSeePrinters) {
            add(
                'printers',
                (printerData?.printers ?? [])
                    .filter(
                        (p) =>
                            fold(p.label_uk).includes(needle) ||
                            fold(p.code).includes(needle) ||
                            fold(p.usb_serial).includes(needle),
                    )
                    .map((p) => ({
                        id: `printer-${p.code}`,
                        title: p.label_uk,
                        hint:
                            p.label_kinds.length > 0
                                ? p.label_kinds.join(', ')
                                : 'Нічого не призначено',
                        section: 'printers' as const,
                    })),
            );
        }

        if (canSeeDevices) {
            const pcs = devicePage?.pcs ?? [];
            add('devices', [
                ...pcs
                    .filter(
                        (pc) =>
                            fold(pc.name).includes(needle) || fold(pc.hostname).includes(needle),
                    )
                    .map((pc) => ({
                        id: `pc-${pc.agent_id}`,
                        title: pc.name,
                        hint: pc.label_uk && pc.hostname ? `ПК ${pc.hostname}` : 'ПК столу',
                        section: 'devices' as const,
                    })),
                ...pcs.flatMap((pc) =>
                    pc.devices
                        .filter((d) =>
                            [d.name, d.serial ?? '', d.product ?? '', d.manufacturer ?? ''].some(
                                (text) => fold(text).includes(needle),
                            ),
                        )
                        .map((d) => ({
                            id: `device-${d.id}`,
                            title: d.name,
                            hint: `${KIND_WORD[d.kind]} на ПК «${pc.name}»${d.present ? '' : ', відсутній'}`,
                            section: 'devices' as const,
                        })),
                ),
            ]);
        }

        return found;
    }, [
        query,
        workers,
        batteries,
        materials,
        posts,
        printerData,
        devicePage,
        canSeePeople,
        canSeeBatteries,
        canSeeWarehouse,
        canSeePosts,
        canSeePrinters,
        canSeeDevices,
        specLabel,
    ]);

    const flat = useMemo(() => groups.flatMap((g) => g.hits), [groups]);

    // «ПМ-2f»: the row that hands the query to the assistant is the last row
    // the cursor walks, after every hit: with hits the cursor still starts on
    // the first of them, and with none it starts on this row.
    const question = query.trim();
    const asking = onContinue !== undefined && question.length >= ASK_MIN;
    const rowCount = flat.length + (asking ? 1 : 0);
    const onAskRow = asking && armed && cursor === flat.length;

    const askAssistant = useMutation({
        mutationFn: (text: string) => assistantApi.ask(text, null, 'panel', EVERYDAY),
        onSuccess: (answer) => {
            setAnswered(answer.thread_id);
            void queryClient.invalidateQueries({ queryKey: assistantKeys.threads() });
        },
    });

    // A palette that remembers last time's query is a palette that opens
    // showing yesterday's answer. Cleared on the way out rather than from an
    // effect on `isOpen`, so there is no render in which the box is stale.
    const close = () => {
        setQuery('');
        setCursor(0);
        setArmed(false);
        setAnswered(null);
        askAssistant.reset();
        onClose();
    };

    // The cursor is an index into a list that is rebuilt on every keystroke, so
    // it goes back to the top with each one — otherwise Enter opens whatever
    // has slid into position 4 since it was set.
    const retype = (value: string) => {
        setQuery(value);
        setCursor(0);
        setArmed(false);
    };

    // Keeps the highlighted row in view while the arrows walk past the fold —
    // read off the DOM rather than held in a ref per row, because the rows are
    // rebuilt from scratch on every keystroke anyway.
    const moveCursor = (to: number) => {
        setCursor(to);
        const rows = listRef.current?.querySelectorAll('[data-hit]');
        rows?.[to]?.scrollIntoView({ block: 'nearest' });
    };

    // The target, not the hit: what the panel acts on is the section and the
    // person, and handing it the label and the hint as well would invite
    // something upstream to start depending on them.
    //
    // A person is the exception since «Р-27» pass 3: the hit opens the person's
    // page (`/panel/people/:id`) — the card and the dossier under it — rather
    // than switching the panel to «Люди».
    const navigate = useNavigate();
    const go = (hit: Hit) => {
        if (hit.section === 'people' && hit.workerId !== undefined) {
            close();
            void navigate(`/panel/people/${hit.workerId}`);
            return;
        }
        onGo({
            section: hit.section,
            ...(hit.workerId === undefined ? {} : { workerId: hit.workerId }),
        });
        close();
    };

    // «ПМ-3» A7: asked here, with «Повсякденні задачі», only on a press on
    // the row; the answer is drawn under the hits. The whole query goes, cut
    // to what the assistant's field holds.
    const ask = () => {
        if (askAssistant.isPending) return;
        setAnswered(null);
        askAssistant.mutate(question.slice(0, QUESTION_LIMIT));
    };

    const continueThere = (threadId: number) => {
        onContinue?.(threadId);
        close();
    };

    const onKeyDown = (event: React.KeyboardEvent) => {
        if (rowCount === 0) return;
        if (event.key === 'ArrowDown') {
            event.preventDefault();
            // From an unarmed row the first arrow lands on the first row:
            // with no hits, that is the assistant's row, now armed.
            setArmed(true);
            moveCursor(armed || flat.length > 0 ? (cursor + 1) % rowCount : 0);
        } else if (event.key === 'ArrowUp') {
            event.preventDefault();
            setArmed(true);
            moveCursor((cursor - 1 + rowCount) % rowCount);
        } else if (event.key === 'Enter') {
            event.preventDefault();
            const hit = flat[cursor];
            if (hit) go(hit);
            else if (onAskRow) ask();
        }
    };

    const rowClass = (isOnCursor: boolean) =>
        `flex min-h-11 w-full items-center justify-between gap-3 rounded-lg border px-3 py-2 text-left transition-colors ${
            isOnCursor ? 'border-accent bg-accent/10' : 'border-line bg-canvas hover:border-accent'
        }`;

    return (
        <Modal isOpen={isOpen} onClose={close} title="Пошук по панелі" size="lg">
            <div>
                {/* The arrows and Enter ride on the field, which is where the
                    focus is: the results are real buttons, so Tab reaches them
                    too and neither way of driving this needs the other. */}
                <Input
                    autoFocus
                    type="search"
                    autoComplete="off"
                    aria-label="Пошук по панелі керування"
                    placeholder={
                        canSeeDevices
                            ? 'Людина, батарея, матеріал, посада, принтер, ПК…'
                            : 'Людина, батарея, матеріал, посада, принтер…'
                    }
                    value={query}
                    onChange={(e) => retype(e.target.value)}
                    onKeyDown={onKeyDown}
                />

                <div ref={listRef} className="mt-4 max-h-[55vh] overflow-y-auto">
                    {query.trim() === '' && (
                        <EmptyState
                            title="Що шукаємо?"
                            description={onContinue ? `${OPENING} ${ASK_INVITE}` : OPENING}
                        />
                    )}

                    {query.trim() !== '' && flat.length === 0 && (
                        <EmptyState
                            title="Нічого не знайдено"
                            description={`За запитом «${query.trim()}» немає нічого ні серед людей, ні серед батарей, матеріалів, посад чи принтерів.`}
                        />
                    )}

                    {groups.map((group) => (
                        <section key={group.section} className="mb-4 last:mb-0">
                            <h3 className="overline mb-2 flex items-baseline justify-between gap-2">
                                <span>{sectionLabel(group.section)}</span>
                                {group.total > group.hits.length && (
                                    <span className="tnum font-normal normal-case text-ink-subtle">
                                        показано {group.hits.length} з {group.total}
                                    </span>
                                )}
                            </h3>
                            <div className="flex flex-col gap-1.5">
                                {group.hits.map((hit) => {
                                    const isOnCursor = flat[cursor]?.id === hit.id;
                                    return (
                                        <button
                                            key={hit.id}
                                            type="button"
                                            data-hit
                                            onMouseEnter={() =>
                                                setCursor(flat.findIndex((h) => h.id === hit.id))
                                            }
                                            onClick={() => go(hit)}
                                            className={rowClass(isOnCursor)}
                                        >
                                            <span className="flex min-w-0 flex-col">
                                                <span className="truncate text-sm font-semibold text-ink">
                                                    {hit.title}
                                                </span>
                                                <span className="truncate text-xs text-ink-muted">
                                                    {hit.hint}
                                                </span>
                                            </span>
                                            <span className="shrink-0 rounded-md bg-surface-raised px-2 py-1 text-xs font-semibold text-ink-muted">
                                                {sectionLabel(hit.section)}
                                            </span>
                                        </button>
                                    );
                                })}
                            </div>
                        </section>
                    ))}

                    {/* A real button like the hits, so a touch and Tab reach it
                        too. Its heading is drawn only under hits: alone, it
                        stands under «Нічого не знайдено». */}
                    {asking && (
                        <section className="mb-4 last:mb-0">
                            {flat.length > 0 && <h3 className="overline mb-2">Асистент</h3>}
                            <button
                                type="button"
                                data-hit
                                onClick={ask}
                                disabled={askAssistant.isPending}
                                className={rowClass(onAskRow)}
                            >
                                <span className="flex min-w-0 flex-col">
                                    <span className="truncate text-sm font-semibold text-ink">
                                        {ASK_ROW}: «{quoted(question)}»
                                    </span>
                                    <span className="text-xs text-ink-muted">{ASK_HINT}</span>
                                </span>
                            </button>
                            {askAssistant.isError && (
                                <p role="alert" className="m-0 mt-2 text-sm text-danger">
                                    {askAssistant.error.message ||
                                        'Сервер не прийняв питання. Спробуйте ще раз.'}
                                </p>
                            )}
                        </section>
                    )}

                    {answered !== null && (
                        <SearchAnswer
                            threadId={answered}
                            onContinue={continueThere}
                            onLeave={close}
                        />
                    )}
                </div>
            </div>
        </Modal>
    );
}
