import type { PcState, StationCard } from '@/api/devices.api';
import { Badge, Button } from '@/components/ui';

import { cardRepair, cardState, tablesLine } from './words';

/**
 * One printer card on its PC: what it is called, whether it can print now, who
 * it prints for, and the one button that proves it («С-3»).
 *
 * The state is the card's own probe — the word the print path reads before it
 * queues a label — so «емуляція (MOCK)» here is the same fact that refuses the
 * run, never a second opinion.
 */
export default function PrinterCardRow({
    card,
    pcState,
    testing,
    onTest,
}: {
    card: StationCard;
    pcState: PcState;
    testing: boolean;
    onTest: (code: string) => void;
}) {
    const state = cardState(card.state);
    const repair = cardRepair(card.state);
    // Nothing to test on a PC that is not talking: the badge already says what
    // a press would answer.
    const testable = pcState === 'online' && card.is_active;

    return (
        <li className="flex flex-wrap items-start justify-between gap-3 py-3">
            <div className="flex min-w-0 flex-col gap-1">
                <span className="flex flex-wrap items-center gap-2">
                    <span className="text-base font-semibold text-ink">{card.label_uk}</span>
                    <Badge tone={state.tone} size="sm">
                        {state.text}
                    </Badge>
                    {!card.is_active && (
                        <Badge tone="neutral" size="sm">
                            картку вимкнено
                        </Badge>
                    )}
                </span>
                <span className="text-sm text-ink-muted">{tablesLine(card.workplaces)}</span>
                <span className="text-xs text-ink-subtle">
                    {card.code}
                    {card.serial ? `, серійний ${card.serial}` : ''}
                </span>
                {repair && <span className="text-sm text-ink-muted">{repair}</span>}
            </div>
            {testable && (
                <Button
                    variant="secondary"
                    size="sm"
                    isLoading={testing}
                    onClick={() => onTest(card.code)}
                >
                    Тестовий друк
                </Button>
            )}
        </li>
    );
}
