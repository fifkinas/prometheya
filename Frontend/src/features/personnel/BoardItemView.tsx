import type { StaffMember } from '@/api/admin.api';
import type { BoardTable, PersonnelItem } from '@/api/personnel.api';
import type { ZoneColor } from '@/api/production.api';
import { workerPhotoUrl } from '@/api/workerPhotos.api';
import { Avatar } from '@/components/ui';
import { shortenName } from '@/features/control-panel/sections/director.utils';
import { TableFace, type TableChip } from '@/features/hall/HallCanvas';
import { surnameOf } from '@/features/hall/hallCodes';
import type { AttendanceLine } from './personnelCodes';

interface BoardItemViewProps {
    item: PersonnelItem;
    /** The worker behind a person card, when the roster has him. */
    member: StaffMember | undefined;
    /** False while the roster is loading or failed: «not in the list» cannot be said yet. */
    rosterLoaded: boolean;
    postLabel: (code: string) => string;
    /** Today's mark on a person card; absent while the attendance read is not in. */
    attendance?: AttendanceLine | undefined;
    /** A frame's «У рамці: N». */
    count?: number | undefined;
    /** A table card's table, read live; undefined while loading or once deleted. */
    table?: BoardTable | undefined;
    /** False until the tables are read: «стола немає» cannot be said yet. */
    tablesLoaded?: boolean;
    /** A table card's rule in words: «Будь-хто», «Лише: …», «Закріплено: …». */
    chip?: string | undefined;
    /**
     * «Я-1»: a card for a table still on paper — the scheme's code and name
     * for it; drawn dashed with «ще немає в книзі залу».
     */
    stub?: { code: string; label: string | null } | undefined;
    /** The rule in a word or two, for a card drawn at a table's own size. */
    short?: string | undefined;
    /** «Я-3»: the tint of the scheme's zone the table stands in. */
    tint?: ZoneColor | null | undefined;
    /** «Я-3»: who the plan seats at the table, as chips on it. */
    seated?: readonly TableChip[] | undefined;
    /** «Я-3»: who sits there now (today's plan only). */
    live?: string | null | undefined;
    /**
     * «ХК-6»: the door's day on a person card, as `doorLine` words with the
     * prefix «Прохідна: »; absent when the viewer may not read the door.
     */
    door?: string | undefined;
}

/** Below this a table card is a table on the scheme, not a card: code and one line. */
const COMPACT_W = 120;
const COMPACT_H = 100;
/** A person card shorter than this is the 2 × 1 one («Я-3»); older 4 × 2 cards keep the face. */
const PERSON_FULL_H = 60;

/**
 * How one item reads on the board («И-6»), drawn as HTML inside the plan.
 *
 * A person card is the face, the short name and the post — what a director
 * scans a brigade by at arm's length. The name and post come from the roster
 * the panel already holds, so a renamed person reads right the moment the
 * roster does; the copies the server stored at the last save are the
 * fallback, and a card whose worker is no longer on the books is drawn muted
 * with the reason rather than left looking like everybody else. Under the
 * post, today's mark — the one fact a director checks before moving a card.
 */
export default function BoardItemView({
    item,
    member,
    rosterLoaded,
    postLabel,
    attendance,
    count,
    table,
    tablesLoaded = false,
    chip,
    stub,
    short,
    tint,
    seated,
    live,
    door,
}: BoardItemViewProps) {
    const p = item.payload;
    switch (item.kind) {
        case 'person': {
            const gone = rosterLoaded && !member;
            const name = member?.full_name ?? p.name_copy ?? '';
            const post = member ? postLabel(member.specialization) : (p.post_copy ?? '');
            if (item.h < PERSON_FULL_H) {
                // «Я-3»: a free card is two cells by one, never larger than a
                // table — the photo dot, the surname, the post, today's mark.
                const photo = member
                    ? workerPhotoUrl(member.id, 'thumb', member.photo_version)
                    : undefined;
                return (
                    <div
                        title={!gone ? door : undefined}
                        className={`flex h-full w-full items-center gap-1 overflow-hidden rounded-[4px] border px-1 leading-none ${
                            gone
                                ? 'border-dashed border-line bg-canvas text-ink-subtle'
                                : 'border-line-strong bg-surface text-ink'
                        }`}
                    >
                        {photo ? (
                            <img
                                src={photo}
                                alt=""
                                width={16}
                                height={16}
                                className="h-4 w-4 shrink-0 rounded-full object-cover"
                            />
                        ) : (
                            <span
                                aria-hidden="true"
                                className="flex h-4 w-4 shrink-0 items-center justify-center rounded-full bg-surface-hover text-[9px] font-semibold"
                            >
                                {(name.trim()[0] ?? '?').toUpperCase()}
                            </span>
                        )}
                        <div className="flex min-w-0 flex-1 flex-col gap-0.5">
                            <p className="m-0 truncate text-[11px] font-semibold">
                                {surnameOf(name) || '—'}
                            </p>
                            <p className="m-0 truncate text-[9px] text-ink-muted">
                                {gone ? 'немає в списку працівників' : post}
                            </p>
                            {!gone && attendance && (
                                <p className="m-0 flex items-center gap-1 truncate text-[9px] font-semibold text-ink-muted">
                                    <span
                                        aria-hidden="true"
                                        className={`h-1.5 w-1.5 shrink-0 rounded-full ${attendance.dot}`}
                                    />
                                    {attendance.text}
                                </p>
                            )}
                        </div>
                    </div>
                );
            }
            return (
                <div
                    className={`flex h-full w-full items-center gap-2 overflow-hidden rounded-md border px-2 ${
                        gone
                            ? 'border-dashed border-line bg-canvas text-ink-subtle'
                            : 'border-line-strong bg-surface text-ink'
                    }`}
                >
                    <Avatar
                        name={name || '?'}
                        src={
                            member
                                ? workerPhotoUrl(member.id, 'thumb', member.photo_version)
                                : undefined
                        }
                        size="sm"
                    />
                    <div className="min-w-0 flex-1 leading-tight">
                        <p className="m-0 truncate text-sm font-semibold">{shortenName(name)}</p>
                        {post && <p className="m-0 truncate text-xs text-ink-muted">{post}</p>}
                        {gone && <p className="m-0 truncate text-xs">немає в списку працівників</p>}
                        {!gone && attendance && (
                            <p className="m-0 flex items-center gap-1.5 truncate text-xs font-semibold text-ink-muted">
                                <span
                                    aria-hidden="true"
                                    className={`h-1.5 w-1.5 shrink-0 rounded-full ${attendance.dot}`}
                                />
                                {attendance.text}
                                {attendance.preliminary && (
                                    <span className="font-normal text-accent-text">попередньо</span>
                                )}
                            </p>
                        )}
                        {!gone && door && (
                            <p className="m-0 truncate text-xs text-ink-muted tabular-nums">
                                {door}
                            </p>
                        )}
                    </div>
                </div>
            );
        }
        case 'text':
            return (
                <div className="h-full w-full overflow-hidden whitespace-pre-wrap break-words rounded-sm border border-dashed border-line px-2 py-1 text-sm leading-snug text-ink">
                    {p.text}
                </div>
            );
        case 'table':
            return (
                <div className="h-full w-full overflow-hidden rounded-sm bg-surface">
                    <table className="w-full table-fixed border-collapse text-xs text-ink">
                        <tbody>
                            {(p.rows ?? []).map((cells, r) => (
                                <tr key={r}>
                                    {cells.map((cell, c) => (
                                        <td
                                            key={c}
                                            className="h-6 truncate border border-line px-1"
                                        >
                                            {cell}
                                        </td>
                                    ))}
                                </tr>
                            ))}
                        </tbody>
                    </table>
                </div>
            );
        case 'workplace': {
            // «И-6d»: the table, its rule, and a slot a dropped person snaps
            // into. The rule chip is the card's data, never its position.
            const gone = !stub && tablesLoaded && !table;
            const off = table !== undefined && !table.is_active;
            const empty = (p.people ?? []).length === 0;
            const code = stub?.code ?? table?.code;
            const label = stub ? (stub.label ?? stub.code) : table?.label_uk;
            if (item.w < COMPACT_W || item.h < COMPACT_H) {
                // «Я-1», «Я-3»: the card at the scheme's box is the table as
                // the hall draws it — the code, who is planned there, «зараз».
                const reserved = !empty || (p.posts ?? []).length > 0;
                const words = stub
                    ? `${label ?? stub.code} — ще немає в книзі залу`
                    : gone
                      ? 'Стола немає в списку столів'
                      : `${label ?? ''}${off ? ' — вимкнено' : ''}`;
                return (
                    <TableFace
                        code={code ?? (gone ? '—' : '…')}
                        label={label}
                        state={stub ? 'stub' : gone ? 'gone' : off ? 'off' : 'on'}
                        monitor={Boolean(table?.station_kind)}
                        tint={tint}
                        reserved={reserved}
                        seated={seated}
                        short={(p.people ?? []).length === 0 ? short : undefined}
                        live={live}
                        title={words}
                    />
                );
            }
            return (
                <div
                    className={`flex h-full w-full flex-col overflow-hidden rounded-md border-2 bg-surface-raised px-2 py-1 ${
                        stub || gone || off
                            ? 'border-dashed border-line text-ink-subtle'
                            : 'border-line-strong text-ink'
                    }`}
                >
                    <div className="flex items-baseline gap-2">
                        <span className="truncate text-sm font-semibold">
                            {label ?? (gone ? 'Стола немає' : '…')}
                        </span>
                        {code && (
                            <span className="shrink-0 font-mono text-xs text-ink-subtle">
                                {code}
                            </span>
                        )}
                        {off && <span className="shrink-0 text-xs">вимкнено</span>}
                    </div>
                    {stub && <p className="m-0 truncate text-xs">ще немає в книзі залу</p>}
                    <div className="min-h-0 flex-1">
                        {empty && (
                            <p className="m-0 mt-1 rounded-sm border border-dashed border-line px-1 py-2 text-center text-xs text-ink-subtle">
                                Перетягніть сюди картку людини
                            </p>
                        )}
                    </div>
                    {p.note && <p className="m-0 truncate text-xs text-ink-muted">{p.note}</p>}
                    {chip && (
                        <p className="m-0 truncate text-xs font-semibold text-ink-muted">{chip}</p>
                    )}
                </div>
            );
        }
        case 'frame':
            return (
                <div className="flex h-full w-full items-baseline gap-3 rounded-md border-2 border-dashed border-line-strong px-3 py-2">
                    <span className="truncate text-sm font-semibold text-ink-muted">{p.label}</span>
                    {count !== undefined && (
                        <span className="shrink-0 text-xs tabular-nums text-ink-subtle">
                            {count > 0 ? `У рамці: ${count}` : 'Порожня'}
                        </span>
                    )}
                </div>
            );
    }
}
