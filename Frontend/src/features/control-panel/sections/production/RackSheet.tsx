import { useState } from 'react';
import { useQuery } from '@tanstack/react-query';

import { productionApi, type RackStage } from '@/api/production.api';
import { productionKeys } from '@/api/queryKeys';
import { Button, Modal, Skeleton } from '@/components/ui';
import { stationErrorText } from '@/features/stations/stationErrors';

import { serialForPeople } from '@/lib/serial';
import { kyivDayClock } from './kyivClock';
import { ageText } from './rackAge';
import { RACK_WAITS_FOR } from './rackWords';
import UnitTimeline from './UnitTimeline';

export interface RackChoice {
    stage: RackStage;
    batteryId: number;
    batteryName: string;
}

interface RackSheetProps {
    rack: RackChoice | null;
    onClose: () => void;
}

/**
 * The packs on one rack of one article, oldest first («П-2»).
 *
 * A serial opens that pack's history in the same sheet, with «До стелажа» to
 * come back — a second dialog stacked on the first would put two crosses on a
 * phone and leave the person guessing which one closes what.
 */
export default function RackSheet({ rack, onClose }: RackSheetProps) {
    const [serial, setSerial] = useState<string | null>(null);

    const close = () => {
        setSerial(null);
        onClose();
    };

    return (
        <Modal
            isOpen={rack !== null}
            onClose={close}
            size="lg"
            placement="bottom"
            title={rack ? `${rack.batteryName} — ${RACK_WAITS_FOR[rack.stage]}` : ''}
        >
            {rack &&
                (serial ? (
                    <div className="flex flex-col gap-4">
                        <Button
                            variant="secondary"
                            size="sm"
                            className="self-start"
                            onClick={() => setSerial(null)}
                        >
                            До стелажа
                        </Button>
                        <UnitTimeline serial={serial} />
                    </div>
                ) : (
                    <RackList rack={rack} onOpen={setSerial} />
                ))}
        </Modal>
    );
}

function RackList({ rack, onOpen }: { rack: RackChoice; onOpen: (serial: string) => void }) {
    const list = useQuery({
        queryKey: productionKeys.rack(rack.stage, rack.batteryId),
        queryFn: () => productionApi.getRack(rack.stage, rack.batteryId),
    });

    if (list.isPending) return <Skeleton lines={5} />;
    if (list.isError) {
        return (
            <div role="alert" className="flex flex-col items-start gap-3 text-sm text-danger">
                {stationErrorText(list.error)}
                <Button size="sm" variant="secondary" onClick={() => void list.refetch()}>
                    Завантажити ще раз
                </Button>
            </div>
        );
    }
    const { units, total } = list.data;
    if (units.length === 0) {
        return <p className="text-sm text-ink-muted">На цьому стелажі цього виробу вже немає.</p>;
    }

    return (
        <div className="flex flex-col gap-2">
            <p className="text-sm text-ink-muted">
                {units.length < total
                    ? `Показано ${units.length} найстаріших з ${total}.`
                    : `Усього: ${total}. Найстаріші — зверху.`}
            </p>
            <ul className="flex flex-col divide-y divide-line rounded-md border border-line">
                {units.map((unit) => (
                    <li key={unit.serial} className="flex flex-wrap items-center gap-x-3 px-3 py-2">
                        <button
                            type="button"
                            onClick={() => onOpen(unit.serial)}
                            className="tnum font-mono text-sm font-semibold text-accent-text underline-offset-2 hover:underline focus-visible:underline"
                        >
                            {serialForPeople(unit.serial)}
                        </button>
                        <span className="tnum text-sm text-ink">{ageText(unit.since)}</span>
                        <span className="tnum text-sm text-ink-muted">
                            {kyivDayClock(unit.since)}
                        </span>
                        <span className="text-sm text-ink-muted">
                            {[unit.last_by_name, unit.last_workplace_code]
                                .filter(Boolean)
                                .join(' · ')}
                        </span>
                        {unit.rework_pass > 1 && (
                            <span className="text-sm text-ink-muted">
                                прохід {unit.rework_pass}
                            </span>
                        )}
                    </li>
                ))}
            </ul>
        </div>
    );
}
