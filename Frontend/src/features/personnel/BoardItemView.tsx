import type { StaffMember } from '@/api/admin.api';
import type { PersonnelItem } from '@/api/personnel.api';
import { workerPhotoUrl } from '@/api/workerPhotos.api';
import { Avatar } from '@/components/ui';
import { shortenName } from '@/features/control-panel/sections/director.utils';

interface BoardItemViewProps {
    item: PersonnelItem;
    /** The worker behind a person card, when the roster has him. */
    member: StaffMember | undefined;
    /** False while the roster is loading or failed: «not in the list» cannot be said yet. */
    rosterLoaded: boolean;
    postLabel: (code: string) => string;
}

/**
 * How one item reads on the board («И-6»), drawn as HTML inside the plan.
 *
 * A person card is the face, the short name and the post — what a director
 * scans a brigade by at arm's length. The name and post come from the roster
 * the panel already holds, so a renamed person reads right the moment the
 * roster does; the copies the server stored at the last save are the
 * fallback, and a card whose worker is no longer on the books is drawn muted
 * with the reason rather than left looking like everybody else.
 */
export default function BoardItemView({
    item,
    member,
    rosterLoaded,
    postLabel,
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
        case 'frame':
            return (
                <div className="h-full w-full rounded-md border-2 border-dashed border-line-strong px-3 py-2">
                    <span className="text-sm font-semibold text-ink-muted">{p.label}</span>
                </div>
            );
    }
}
