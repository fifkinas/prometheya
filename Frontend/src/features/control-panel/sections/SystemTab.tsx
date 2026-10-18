import { CardBoundary } from '@/TabletApp/components/CardBoundary';
import HikConnectPanel from '@/features/control-panel/sections/system/HikConnectPanel';
import HostLoadPanel from '@/features/control-panel/sections/system/HostLoadPanel';
import MergeRulesPanel from '@/features/control-panel/sections/system/MergeRulesPanel';
import RetentionPanel from '@/features/control-panel/sections/system/RetentionPanel';
import WorkBreaksCard from '@/features/control-panel/sections/system/WorkBreaksCard';
import { rankOf, SUPERVISOR_RANK } from '@/lib/roles';

/**
 * «Система» — the server itself, from the control panel.
 *
 * Created by «К-N13» (11.09.2026) with one card, the server load, so that the
 * batch's other system settings have a home to land in. Gated like every
 * section here: `access_control_panel` for the panel, `manage_system` for the
 * section (nav.ts) — and the route behind each card checks again.
 *
 * «Зберігання даних» has a door of its own since «Ш-5» (16.10.2026): rank 5 and
 * up, «Керівник зміни», «Директор», «Програміст», whatever is ticked on a card.
 * Below it the card is not drawn — a card that answers 403 is worse than none
 * (the «Л-2d» rule) — and one line in its place says who changes the windows.
 * Under view-as the rank is the viewed person's, as every door reads it.
 *
 * «Перерви на заводі» («ХК-7», 18.10.2026): the breaks the door's net time
 * subtracts, as dated rows. The section is `manage_system`, the right its
 * writes check, so the card is always drawn here.
 *
 * Every card sits in its own `CardBoundary`: one card that throws says so and
 * the rest of the tab keeps working.
 *
 * «Hik-Connect» («ХК-3», 18.10.2026) needs no door of its own: the section's
 * own MANAGE_SYSTEM is the right every route behind it checks (design §6).
 *
 * «И-1» adds the rest (database export, the standby, the runbooks) and moves
 * `KioskPasswordCard` here from «Принтери»; until then that card stays where
 * people already find it.
 */
interface SystemTabProps {
    viewerRole: string;
    viewerRank: number | null | undefined;
}

const RETENTION_DOOR_LINE = 'Вікна зберігання даних змінюють керівник зміни, директор і програміст';

export default function SystemTab({ viewerRole, viewerRank }: SystemTabProps) {
    const mayKeep = rankOf(viewerRank, viewerRole) >= SUPERVISOR_RANK;
    return (
        <div className="flex flex-col gap-6">
            <CardBoundary name="Навантаження сервера">
                <HostLoadPanel />
            </CardBoundary>
            {mayKeep ? (
                <CardBoundary name="Зберігання даних">
                    <RetentionPanel />
                </CardBoundary>
            ) : (
                <p className="rounded-lg border border-line px-4 py-3 text-sm text-ink-muted">
                    {RETENTION_DOOR_LINE}
                </p>
            )}
            <CardBoundary name="Hik-Connect">
                <HikConnectPanel />
            </CardBoundary>
            <CardBoundary name="Правила злиття явки">
                <MergeRulesPanel />
            </CardBoundary>
            <CardBoundary name="Перерви на заводі">
                <WorkBreaksCard />
            </CardBoundary>
        </div>
    );
}
