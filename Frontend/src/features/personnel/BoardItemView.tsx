import type { StaffMember } from '@/api/admin.api';
import type { BoardTable, PersonnelItem } from '@/api/personnel.api';
import { workerPhotoUrl } from '@/api/workerPhotos.api';
import { Avatar } from '@/components/ui';
import { shortenName } from '@/features/control-panel/sections/director.utils';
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
}

/** Below this a table card is a table on the scheme, not a card: code and one line. */
const COMPACT_W = 120;
const COMPACT_H = 100;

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
}: BoardItemViewProps) {
    const p = item.payload;
    switch (item.kind) {
        case 'person': {
            const gone = rosterLoaded && !member;
            const name = member?.full_name ?? p.name_copy ?? '';
            const post = member ? postLabel(member.specialization) : (p.post_copy ?? '');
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
                // «Я-1»: the card at the scheme's box — a 40 px table holds
                // its code and one line; the rest is in the inspector.
                const reserved = !empty || (p.posts ?? []).length > 0;
                return (
                    <div
                        className={`flex h-full w-full flex-col items-center justify-center overflow-hidden rounded-sm border px-0.5 text-center leading-none ${
                            stub || gone || off
                                ? 'border-dashed border-line text-ink-subtle'
                                : reserved
                                  ? 'border-accent bg-accent/20 text-ink'
                                  : 'border-line-strong bg-surface text-ink'
                        }`}
                    >
                        <span className="max-w-full truncate font-mono text-[9px] font-semibold">
                            {code ?? (gone ? '—' : '…')}
                        </span>
                        {short && (
                            <span className="mt-0.5 max-w-full truncate text-[7px]">{short}</span>
                        )}
                    </div>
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
