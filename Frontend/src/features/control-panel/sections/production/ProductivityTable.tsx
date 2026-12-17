import type { ProductivityPerson } from '@/api/productivity.api';

import { tempoText } from '@/features/production/tempo';

import {
    NO_TEMPO,
    NO_TEMPO_TITLE,
    PER_HOUR_HEADER,
    STAGE_TITLES,
    perHourWords,
    plainNumber,
} from './productivityWords';

/**
 * A person × a stage, as `services/productivity.py` reads the scan log over a
 * range («У-3», «У-3b», 02.10.2026). One table for «Люди → За період» and for
 * «Хто робив» on an order: a person who welded and then soldered is two rows
 * under one name, because people change trades. The tempo reads as packs an
 * hour of work («200»), the time a pack takes under it («18 с на штуку»).
 */

interface ProductivityTableProps {
    rows: ProductivityPerson[];
    /** The norm-days column: a period's read has it, an order's does not. */
    withNorm: boolean;
    /** A name as a button that opens the person's card; absent — the name is text. */
    onOpen?: (person: ProductivityPerson) => void;
}

export default function ProductivityTable({ rows, withNorm, onOpen }: ProductivityTableProps) {
    return (
        <div className="overflow-x-auto">
            <table className="w-full border-collapse text-sm tabular-nums">
                <thead>
                    <tr className="border-b border-line text-left text-ink-muted">
                        <th scope="col" className="py-2 pr-4 font-semibold">
                            Працівник
                        </th>
                        <th scope="col" className="px-2 py-2 font-semibold">
                            Етап
                        </th>
                        <th scope="col" className="px-2 py-2 text-right font-semibold">
                            Виробів
                        </th>
                        <th scope="col" className="px-2 py-2 text-right font-semibold">
                            Днів
                        </th>
                        <th scope="col" className="px-2 py-2 text-right font-semibold">
                            За день
                        </th>
                        <th
                            scope="col"
                            className="px-2 py-2 text-right font-semibold"
                            title="Штук за годину від медіани проміжків між скануваннями, перерви не враховано"
                        >
                            {PER_HOUR_HEADER}
                        </th>
                        {withNorm && (
                            <th
                                scope="col"
                                className="px-2 py-2 text-right font-semibold"
                                title="Сума часток денної норми за дні періоду - лише там, де норму задано"
                            >
                                Норм-днів
                            </th>
                        )}
                    </tr>
                </thead>
                <tbody>
                    {rows.map((person, personIndex) =>
                        person.stages.map((stage, index) => (
                            <tr
                                // By place, not by id: masked rows all carry a null one.
                                key={`${person.worker_id ?? `masked-${personIndex}`}-${stage.stage}`}
                                className={
                                    index === person.stages.length - 1
                                        ? 'border-b border-line'
                                        : undefined
                                }
                            >
                                {index === 0 && (
                                    <th
                                        scope="rowgroup"
                                        rowSpan={person.stages.length}
                                        className="py-2 pr-4 text-left align-top font-normal"
                                    >
                                        {onOpen && person.worker_id !== null ? (
                                            <button
                                                type="button"
                                                onClick={() => onOpen(person)}
                                                className="min-h-11 text-left font-semibold text-accent-text underline-offset-2 hover:underline md:min-h-0"
                                            >
                                                {person.full_name}
                                            </button>
                                        ) : (
                                            <span className="font-semibold text-ink">
                                                {person.full_name}
                                            </span>
                                        )}
                                        {person.post_label && (
                                            <span className="block text-ink-muted">
                                                {person.post_label}
                                            </span>
                                        )}
                                    </th>
                                )}
                                <td className="px-2 py-2 text-ink">{STAGE_TITLES[stage.stage]}</td>
                                <td className="px-2 py-2 text-right text-ink">
                                    {plainNumber(stage.packs)}
                                </td>
                                <td className="px-2 py-2 text-right text-ink">{stage.days}</td>
                                <td className="px-2 py-2 text-right text-ink">
                                    {plainNumber(stage.packs_a_day)}
                                </td>
                                <td
                                    className="px-2 py-2 text-right text-ink"
                                    title={
                                        stage.tempo === null
                                            ? NO_TEMPO_TITLE
                                            : `Медіана ${stage.tempo.n} проміжків між скануваннями`
                                    }
                                >
                                    {stage.tempo === null ? (
                                        <span className="text-ink-muted">{NO_TEMPO}</span>
                                    ) : (
                                        <>
                                            {perHourWords(stage)}
                                            <span className="block text-xs text-ink-muted">
                                                {tempoText(stage.tempo.median_seconds)} на штуку
                                            </span>
                                        </>
                                    )}
                                </td>
                                {withNorm && (
                                    <td className="px-2 py-2 text-right text-ink">
                                        {stage.norm_days === null
                                            ? '-'
                                            : stage.norm_days.toLocaleString('uk-UA', {
                                                  maximumFractionDigits: 2,
                                              })}
                                    </td>
                                )}
                            </tr>
                        )),
                    )}
                </tbody>
            </table>
        </div>
    );
}
