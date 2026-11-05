import { CardBoundary } from '@/TabletApp/components/CardBoundary';
import AccessesCard from '@/features/control-panel/sections/system/AccessesCard';
import BackupPanel from '@/features/control-panel/sections/system/BackupPanel';
import HikConnectPanel from '@/features/control-panel/sections/system/HikConnectPanel';
import HostLoadPanel from '@/features/control-panel/sections/system/HostLoadPanel';
import KioskPasswordCard from '@/features/control-panel/sections/system/KioskPasswordCard';
import MergeRulesPanel from '@/features/control-panel/sections/system/MergeRulesPanel';
import RetentionPanel from '@/features/control-panel/sections/system/RetentionPanel';
import ShiftScheduleCard from '@/features/control-panel/sections/system/ShiftScheduleCard';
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
 * «Hik-Connect» («ХК-3», 18.10.2026) needs no door of its own: the section's
 * own MANAGE_SYSTEM is the right every route behind it checks (design §6).
 *
 * «И-1» (18.10.2026) added «Резервна копія», drawn for the «Програміст» card
 * alone (its routes are behind `RequireProgrammer`; nobody else is told it
 * exists, since there is nothing they could do with it), and moved
 * `KioskPasswordCard` here from «Принтери» with its gates unchanged: the
 * section's own `manage_system`, the emergency reset from rank 5. The copies
 * stand right after the server's load; the tablet password stays last, after
 * the breaks, as device administration was last on the printers tab too.
 *
 * «Доступи та офбординг» («И-5b», 23.10.2026) is drawn for `manage_accesses`
 * alone — «Директор» and «Програміст», not the shift lead whose
 * `manage_system` opens this tab — right after the copies, since both are
 * about what the plant would lose. Below the right one line names who keeps
 * the registry, as «Зберігання даних» does, instead of a card that answers 403.
 *
 * «Початок зміни» («ТГ-1», 05.11.2026) stands above the breaks, its neighbour in
 * the plant's day: `manage_system`, the right its route checks.
 *
 * Every card sits in its own `CardBoundary`: one card that throws says so and
 * the rest of the tab keeps working.
 */
interface SystemTabProps {
    viewerRole: string;
    viewerRank: number | null | undefined;
    /** `manage_accesses`, from the viewer's permissions (view-as reads the viewed person's). */
    canManageAccesses?: boolean;
}

const RETENTION_DOOR_LINE = 'Вікна зберігання даних змінюють керівник зміни, директор і програміст';
const ACCESSES_DOOR_LINE =
    'Реєстр спільних доступів і списки офбордингу веде директор і програміст';

export default function SystemTab({
    viewerRole,
    viewerRank,
    canManageAccesses = false,
}: SystemTabProps) {
    const rank = rankOf(viewerRank, viewerRole);
    const mayKeep = rank >= SUPERVISOR_RANK;
    return (
        <div className="flex flex-col gap-6">
            <CardBoundary name="Навантаження сервера">
                <HostLoadPanel />
            </CardBoundary>
            {viewerRole === 'programmer' && (
                <CardBoundary name="Резервна копія">
                    <BackupPanel />
                </CardBoundary>
            )}
            {canManageAccesses ? (
                <CardBoundary name="Доступи та офбординг">
                    <AccessesCard />
                </CardBoundary>
            ) : (
                <p className="rounded-lg border border-line px-4 py-3 text-sm text-ink-muted">
                    {ACCESSES_DOOR_LINE}
                </p>
            )}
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
            <CardBoundary name="Початок зміни">
                <ShiftScheduleCard />
            </CardBoundary>
            <CardBoundary name="Перерви на заводі">
                <WorkBreaksCard />
            </CardBoundary>
            <CardBoundary name="Пароль планшетів">
                <KioskPasswordCard canEmergencyReset={rank >= SUPERVISOR_RANK} />
            </CardBoundary>
        </div>
    );
}
