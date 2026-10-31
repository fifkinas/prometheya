import { plural } from '@/lib/plural';

import { serialForPeople } from '@/lib/serial';
import { heldWord, hmOf } from './outboxWords';
import { useOutbox } from './useOutbox';

/** How many held scans the list names one by one; the rest are a count. */
const ROWS_SHOWN = 5;

/**
 * The scans this device still holds, and what became of the ones the flush
 * sent and the server refused («СК-20»). Under the tile, because the tile
 * shows one scan and a queue is many: a refusal of a scan beeped twenty
 * minutes ago must still be said somewhere, never dropped in silence.
 */
export default function OutboxList() {
    const { rows, refused } = useOutbox();
    if (rows.length === 0 && refused.length === 0) return null;
    const rest = rows.length - ROWS_SHOWN;

    return (
        <div className="flex flex-col gap-[0.5vmin] rounded-md px-[2vmin] py-[1vmin] text-st-body">
            {rows.length > 0 && (
                <div className="text-warning">
                    <p className="font-semibold">
                        {`На цьому пристрої ${plural(rows.length, 'чекає', 'чекають', 'чекають')} ${rows.length} ${plural(rows.length, 'скан', 'скани', 'сканів')}:`}
                    </p>
                    <ul>
                        {rows.slice(0, ROWS_SHOWN).map((row) => (
                            <li key={row.client_id} className="tnum">
                                {`${serialForPeople(row.serial)} · ${hmOf(row.scanned_at)} — ${heldWord(row)}`}
                            </li>
                        ))}
                    </ul>
                    {rest > 0 && <p>{`і ще ${rest}`}</p>}
                </div>
            )}
            {refused.map((entry) => (
                <p key={`${entry.serial}-${entry.at}`} className="font-semibold text-danger">
                    {`${serialForPeople(entry.serial)} не прийнято (${hmOf(entry.at)}): ${entry.message}`}
                </p>
            ))}
        </div>
    );
}
